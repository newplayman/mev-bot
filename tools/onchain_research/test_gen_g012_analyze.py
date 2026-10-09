#!/usr/bin/env python3
"""Offline unit and readiness tests for G012 transaction accounting."""
from __future__ import annotations

import json
import sys
import unittest
from decimal import Decimal
from pathlib import Path

# Ensure local module is importable
CURRENT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(CURRENT_DIR))

from gen_g012_analyze import LIQUIDATE_TOPIC, analyze_rows, read_input, sha256_file


def make_sample_tx(tx_hash="0x1", **overrides):
    tx = {
        "tx_hash": tx_hash,
        "market_id": "0xmarket",
        "market_symbol": "cbXRP/USDC",
        "timestamp_utc": "2026-09-15T12:00:00Z",
        "liquidator": "0xabc",
        "position_id": "0xpos1",
        "receipt_status": "success",
        "realized_evidence": True,
        "debt_repaid_complete": True,
        "collateral_disposition_complete": True,
        "cash_flows": [
            {
                "flow_id": f"{tx_hash}:sale",
                "evidence_type": "realized_external_cashflow",
                "kind": "collateral_sale_proceeds",
                "amount_raw": "100000000",
                "decimals": 6,
                "historical_usd": "1",
            },
            {
                "flow_id": f"{tx_hash}:repay",
                "evidence_type": "realized_external_cashflow",
                "kind": "debt_repaid",
                "amount_raw": "80000000",
                "decimals": 6,
                "historical_usd": "1",
            },
            # Quote estimate must NOT be counted as realized proceeds
            {
                "flow_id": f"{tx_hash}:quote",
                "evidence_type": "quote_estimate",
                "kind": "quote_output",
                "amount_raw": "99999999",
                "decimals": 6,
                "historical_usd": "1",
            },
        ],
        "fees": {
            "l2_execution": {"amount_raw": "1000000000000000", "decimals": 18, "historical_usd": "2000"},  # 0.001 ETH = $2
            "l1_data": {"amount_raw": "500000000000000", "decimals": 18, "historical_usd": "2000"},       # 0.0005 ETH = $1
        },
        "flash_loan_fee": {"amount_raw": "100000", "decimals": 6, "historical_usd": "1"},                 # 0.1 USDC = $0.1
    }
    tx.update(overrides)
    return tx


class TestG012OfflineAccountingLogic(unittest.TestCase):
    """Unit tests for offline accounting rules and boundary handling."""

    def test_token_isolation_and_known_net_deduction(self):
        tx = make_sample_tx()
        result = analyze_rows([tx], {
            "coverage_complete": True,
            "fixed_window_utc": ["2026-09-01T00:00:00Z", "2026-10-01T00:00:00Z"],
            "complete_utc_days": ["2026-09-15"],
        })
        actor = result["liquidators"][0]
        # Proceeds: $100, Repaid: $80, Gas: $3 (L2: $2 + L1: $1), Flash fee: $0.1 -> Net: $16.90
        self.assertTrue(actor["net_complete"])
        self.assertEqual(Decimal(actor["net_realized_usd"]), Decimal("16.900000000000000000"))
        self.assertEqual(Decimal(actor["gross_debt_repaid_usd"]), Decimal("80.000000"))
        self.assertEqual(Decimal(actor["gas_l2_execution_eth"]), Decimal("0.001"))
        self.assertEqual(Decimal(actor["gas_l1_data_eth"]), Decimal("0.0005"))

        # Verify token isolated accounting in summary
        token_acct = result["token_isolated_accounting"]
        self.assertIn("USDC", token_acct["debt_repaid_by_token"])
        self.assertEqual(token_acct["debt_repaid_by_token"]["USDC"]["amount_formatted"], "80.000000")
        self.assertEqual(token_acct["fees_by_token"]["ETH"]["total_gas_eth"], "0.001500000000000000")

    def test_missing_price_or_collateral_sale_keeps_net_unknown(self):
        # When collateral disposition is incomplete, net must be None (UNKNOWN), NOT 0
        tx = make_sample_tx(collateral_disposition_complete=False)
        result = analyze_rows([tx], {"coverage_complete": True})
        actor = result["liquidators"][0]
        self.assertFalse(actor["net_complete"])
        self.assertIsNone(actor["net_realized_usd"])
        self.assertIn("collateral_sale_or_unsold_inventory_not_reconciled", actor["missing_evidence"])

    def test_concentration_separates_gross_and_net_denominators(self):
        tx_known = make_sample_tx("0x1", liquidator="0xliq1")
        tx_unknown = make_sample_tx("0x2", liquidator="0xliq2", collateral_disposition_complete=False)
        result = analyze_rows([tx_known, tx_unknown], {"coverage_complete": False})

        net_conc = result["concentration"]["realized_net_known_set"]
        gross_conc = result["concentration"]["gross_debt_repaid_known_set"]

        # Gross denominator is 80 + 80 = 160
        self.assertEqual(Decimal(gross_conc["denominator_usd"]), Decimal("160.000000"))
        self.assertEqual(Decimal(gross_conc["top1"]), Decimal("0.5"))

        # Net denominator only counts completed net txs (80 - fees etc = 16.90)
        self.assertEqual(Decimal(net_conc["denominator_usd"]), Decimal("16.900000000000000000"))
        self.assertEqual(net_conc["actors_count"], 1)

    def test_transmit_offset_and_same_block_ordering(self):
        tx1 = make_sample_tx(
            "0x1",
            transmit_block_number=100,
            liquidation_block_number=100,
            transmit_transaction_index=3,
            liquidation_transaction_index=8,
        )
        tx2 = make_sample_tx(
            "0x2",
            transmit_block_number=100,
            liquidation_block_number=102,
            transmit_transaction_index=3,
            liquidation_transaction_index=1,
        )
        result = analyze_rows([tx1, tx2], {"coverage_complete": True})
        timing = result["timing_and_position"]
        self.assertIsNone(timing["transmit_to_liquidation_block_offset_counts"])
        self.assertIsNone(timing["same_block_liquidation_after_transmit_count"])
        self.assertEqual(timing["estimated_samples_rejected_count"], 2)
        self.assertIsNone(timing["latency_sample_count"])

    def test_receipt_event_key_preserves_multiple_logs_and_deduplicates_gas(self):
        topic = [LIQUIDATE_TOPIC, "0x" + "11" * 32, "0x" + "00" * 12 + "22" * 20, "0x" + "00" * 12 + "33" * 20]
        receipt = {"tx_hash": "0xaa", "receipt": {"logs": [
            {"topics": topic, "logIndex": "0x1", "transactionHash": "0xaa", "blockNumber": "0xa", "transactionIndex": "0x2"},
            {"topics": topic, "logIndex": "0x2", "transactionHash": "0xaa", "blockNumber": "0xa", "transactionIndex": "0x2"},
        ]}}
        result = analyze_rows([make_sample_tx("0xaa")], {"coverage_complete": False}, {"baseline_events": 2}, [receipt])
        counts = result["transaction_counts"]
        self.assertEqual(counts["total_liquidation_events"], 2)
        self.assertEqual(counts["unique_event_keys_count"], 2)
        self.assertEqual(counts["census_reconciliation"]["multiple_liquidation_event_transactions"], 1)
        self.assertEqual(result["token_isolated_accounting"]["fees_by_token"]["ETH"]["known_gas_subset_transactions"], 1)

    def test_missing_gas_is_not_zero(self):
        tx = make_sample_tx(fees={"l2_execution": {"amount_raw": "1"}})
        result = analyze_rows([tx], {"coverage_complete": False})
        gas = result["token_isolated_accounting"]["fees_by_token"]["ETH"]
        self.assertEqual(gas["gas_missing_transactions"], 1)
        self.assertEqual(gas["total_gas_eth_status"], "known_subset_only")
        self.assertIsNone(gas["l1_data_eth"])
        self.assertIsNone(gas["total_gas_eth"])


class TestG012RecoveryReadiness(unittest.TestCase):
    """Readiness tests against the actual raw dataset in g014_recovery."""

    @classmethod
    def setUpClass(cls):
        cls.data_dir = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g012/g014_recovery")
        cls.has_raw_data = cls.data_dir.is_dir() and (cls.data_dir / "DATA_READY.json").is_file()

    def test_raw_dataset_integrity_and_accounting(self):
        if not self.has_raw_data:
            self.skipTest("g014_recovery raw directory not found")

        manifest, rows, provenance, receipts = read_input(self.data_dir)

        # 1. Manifest and SHA verification
        self.assertFalse(manifest.get("coverage_complete"))
        self.assertTrue(manifest.get("metadata", {}).get("is_final"))
        self.assertEqual(len(rows), 616)
        self.assertEqual(len(provenance["analysis_inputs"]), 1)
        self.assertEqual(len(receipts), 616)
        self.assertEqual(provenance["analysis_inputs"][0]["verified"], "true")
        self.assertEqual(
            provenance["analysis_inputs"][0]["sha256"],
            "c84a137bc0bd053fd45b88c5bd226bb16f85ef2c22815014f06b07fa225c1cff",
        )
        self.assertEqual(provenance.get("collector_pid"), 76086)

        # 2. Run offline accounting
        result = analyze_rows(rows, manifest, provenance, receipts)

        # 3. Verify strict UNKNOWN semantics on 616 condition sample
        self.assertEqual(result["transaction_counts"]["unique_tx_rows"], 616)
        self.assertEqual(result["transaction_counts"]["net_complete_transactions"], 0)
        self.assertFalse(result["coverage"]["coverage_complete"])

        # 4. Token-isolated volume verification
        token_acct = result["token_isolated_accounting"]
        self.assertIn("USDC", token_acct["debt_repaid_by_token"])
        self.assertEqual(token_acct["debt_repaid_by_token"]["USDC"]["amount_formatted"], "1011429.962161")

        # 5. Estimated transmit positions are rejected as non-evidence.
        timing = result["timing_and_position"]
        self.assertEqual(timing["estimated_samples_rejected_count"], 320)
        self.assertIsNone(timing["latency_sample_count"])
        self.assertIsNone(timing["same_block_liquidation_after_transmit_count"])
        self.assertEqual(result["transaction_counts"]["total_liquidation_events"], 1258)
        self.assertEqual(result["transaction_counts"]["unique_event_keys_count"], 1258)
        self.assertEqual(result["transaction_counts"]["census_reconciliation"]["baseline_events"], 1257)

        # 6. Concentration separation
        self.assertIsNone(result["concentration"]["realized_net_known_set"]["top1"])
        self.assertEqual(result["concentration"]["realized_net_known_set"]["status"], "unknown_nonpositive_or_empty_denominator")
        self.assertIsNotNone(result["concentration"]["gross_debt_repaid_known_set"]["top1"])
        self.assertEqual(result["concentration"]["gross_debt_repaid_known_set"]["status"], "known_subset_only")


if __name__ == "__main__":
    unittest.main()
