from __future__ import annotations

import unittest
from eth_utils import keccak

from reconcile_daily import reconcile_rows


class CrashWindowReconciliationTests(unittest.TestCase):
    def test_window_filter_reconciles_crash_transactions_only(self):
        contract="0x0000000000000000000000000000000000000010"
        token="0x0000000000000000000000000000000000000020"
        window="crash-20261013-01"
        topic="0x"+keccak(text="Liquidated(bytes32,address,uint256,uint256,uint256,uint256)").hex()
        profit=25_000_000
        receipt={"status":"0x1","gasUsed":"0x10000","effectiveGasPrice":"0x3b9aca00",
            "logs":[{"address":contract,"topics":[topic],"data":"0x"+"0"*64+"0"*64+f"{profit:064x}"+"0"*64+"0"*64+"0"*64}]}
        results=[{"tx_hash":"0xcrash","utc_day":"2026-10-13","status":1,"loan_token":token,
                  "crash_tier_window_id":window,"receipt":receipt},
                 {"tx_hash":"0xnormal","utc_day":"2026-10-13","status":1,"loan_token":token,
                  "receipt":receipt}]
        fees=[{"tx_hash":"0xcrash","cost_usd":0.1},{"tx_hash":"0xnormal","cost_usd":0.1}]
        output=reconcile_rows(results,fees,"2026-10-13",contract,{token:6},{token:1.0},3000,window)
        self.assertTrue(output["reconciled"])
        self.assertEqual(output["crash_window_id"],window)
        self.assertEqual([row["tx_hash"] for row in output["transactions"]],["0xcrash"])
        self.assertAlmostEqual(output["transactions"][0]["profit_usd"],25.0)
