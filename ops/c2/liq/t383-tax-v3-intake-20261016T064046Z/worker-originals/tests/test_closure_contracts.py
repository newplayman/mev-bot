from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from closure_contracts import loan_net_status, sample_transfer_rate


class ClosureContractTests(unittest.TestCase):
    def test_unequal_loan_repayment_is_unknown(self):
        self.assertEqual(loan_net_status(1000, 999), {"status": "UNKNOWN", "net": -1})

    def test_equal_loan_repayment_is_balanced(self):
        self.assertEqual(loan_net_status(1000, 1000), {"status": "BALANCED", "net": 0})

    def test_zero_amount_tax_rate_is_degenerate(self):
        self.assertEqual(sample_transfer_rate(0, 0)["status"], "DEGENERATE")
        self.assertIsNone(sample_transfer_rate(0, 0)["bps"])

    def test_nonzero_transfer_keeps_exact_fraction(self):
        result = sample_transfer_rate(10000, 9999)
        self.assertEqual(result["status"], "DEFINED_SAMPLE_ONLY")
        self.assertEqual(result["loss"], 1)
        self.assertEqual((result["bps_numerator"], result["bps_denominator"]), (10000, 10000))


if __name__ == "__main__":
    unittest.main(verbosity=2)
