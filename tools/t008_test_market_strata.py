#!/usr/bin/env python3
"""Small offline contract checks for T008 grouping and cautious delay handling."""
import unittest

from tools.t008_market_strata import classify, summarize


def event(market_id, ts, liquidator, symbol="PT-TEST", name="PT Test"):
    return {
        "timestamp": ts,
        "market": {
            "marketId": market_id,
            "lltv": "915000000000000000",
            "loanAsset": {"address": "0xloan", "symbol": "USDC"},
            "collateralAsset": {"address": "0xcoll", "symbol": symbol, "name": name},
        },
        "data": {"liquidator": liquidator},
    }


class T008StrataTests(unittest.TestCase):
    def test_grouping_window_and_sparse_candidate(self):
        rows = summarize([
            event("0xA", 1_000_000, "0x1"),
            event("0xa", 1_000_001, "0x1"),
            event("0xB", 1_000_002, "0x2", "RLP", "Resolv Liquidity Provider Token"),
        ], {})
        a = next(x for x in rows if x["marketId"] == "0xa")
        self.assertEqual((a["events90d"], a["events30d"], a["liquidators90d"]), (2, 2, 1))
        self.assertTrue(a["candidate_low_competitor"])
        self.assertEqual(a["delayAtLeast3EvidenceN"], 0)
        self.assertIn("unknown", a["oracleType"])
        self.assertEqual(classify("RLP", "Resolv Liquidity Provider Token"), "vault/LP share possible (symbol/name heuristic)")

    def test_delay_probes_are_not_promoted_to_crossline_claim(self):
        obs = {("0xtx", "2"): {"event": {"market_id": "0xa", "block": 10}, "status": "params_ok",
              "snapshots": [{"block": 7, "status": "success", "debt_assets_up_raw": "101", "max_borrow_assets_raw": "100"},
                            {"block": 6, "status": "success", "debt_assets_up_raw": "99", "max_borrow_assets_raw": "100"}]}}
        row = summarize([event("0xa", 1_000_000, "0x1")], obs)[0]
        self.assertEqual(row["delaySampleN"], 1)
        self.assertEqual(row["observedLookbackBlocksMax"], 4)
        self.assertEqual(row["delayAtLeast3EvidenceN"], 1)
        self.assertTrue(row["candidate_delay"])


if __name__ == "__main__":
    unittest.main()
