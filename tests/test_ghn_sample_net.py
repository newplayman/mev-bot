import os
import unittest

from tools.onchain_research.ghn_sample_net import CASES, run


RAW = os.environ.get(
    "GHN_SAMPLE_RAW",
    "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/gh_rh_incumbent/final-repair/repair-out8",
)


class RealRepairOut8Tests(unittest.TestCase):
    def test_all_three_fixed_candidates_rebuild_from_original_bodies(self):
        cases = run(RAW)
        self.assertEqual({case["tx_hash"] for case in cases}, set(CASES))
        self.assertEqual(len(cases), 3)
        self.assertTrue(all(case["block_hash"].startswith("0x") for case in cases))
        self.assertTrue(all(len(case["raw"]) == 3 for case in cases))
        self.assertTrue(all(case["strict_realized_net_usd"].startswith("UNKNOWN") for case in cases))

    def test_real_samples_do_not_conflate_from_and_to_or_unknown_usd(self):
        cases = {case["tx_hash"]: case for case in run(RAW)}
        first = cases["0x7f68dda715325d0595caba56a0f85580edc1a5c8e0cb8ba139a0e81d9505ae60"]
        second = cases["0xba2a6b49283bf6ea4f3f2a38d3e71db179db2dac3107cc767d1633a990c1adde"]
        self.assertEqual(first["flows_by_endpoint"]["native_wei"]["from"], 27888460659303)
        self.assertEqual(second["flows_by_endpoint"]["native_wei"]["from"], -857667740137767)
        self.assertEqual(first["flows_by_endpoint"]["to"], {})
        self.assertEqual(second["flows_by_endpoint"]["to"], {})
        self.assertEqual(first["pricing"]["usd_cash_pnl"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
