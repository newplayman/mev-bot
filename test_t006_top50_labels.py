"""Unit and integration tests for T006 TOP 50 samples audit and mechanism classification.

Test Coverage:
1. Duplicate hash deduplication (highest finite net kept).
2. TOP 50 finite filtering and sorting (ignoring NaN, Inf, null).
3. Null net_usd quarantine (never treated as 0).
4. Quarantine status and evidence contradiction (reverted receipt).
5. Quarantine status on creation block contradiction (creation_block >= arb_block).
6. False borrow FlashLoan is NOT liquidation.
7. New token name/symbol containing 'LST' is NOT LST rate arb.
8. Planted evidence flip: UNKNOWN -> VERIFIED (flip) -> CONTRADICTION (flip back to UNKNOWN).
9. Mutually exclusive mechanism conservation and structural route overlap.
10. Sample degeneracy detection (n < 5 flagged as DEGENERATE).
11. Real TOP 50 basis audit execution (if basis file exists).
12. Fixtures retain policy: external TMPDIR without any delete/rmdir/unlink calls.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import tempfile
import unittest

from tools.chain_census.t006_top50_labels import (
    compute_audit,
    compute_file_sha256,
    extract_structural_features,
    is_finite_number,
    load_basis,
    load_evidence,
    run_audit,
)


class TestT006Top50Labels(unittest.TestCase):
    def setUp(self) -> None:
        # Strictly retain fixtures: create directory without cleanup
        self.test_dir = Path(tempfile.mkdtemp(prefix="t006_test_fixtures_"))

    def test_duplicate_hash_deduplication(self) -> None:
        """Verifies duplicate tx_hash is deduplicated and highest finite net_usd is preserved."""
        basis_file = self.test_dir / "basis_dup.jsonl"
        rows = [
            {"type": "metadata", "schema": "test"},
            {
                "tx_hash": "0xaaa111",
                "net_usd": 10.5,
                "confirmed_gross_usd": 12.0,
                "gas_usd": 1.5,
                "block_number": 100,
                "swap_count": 2,
            },
            {
                "tx_hash": "0xaaa111",
                "net_usd": 25.0,  # Duplicate with higher finite net
                "confirmed_gross_usd": 27.0,
                "gas_usd": 2.0,
                "block_number": 100,
                "swap_count": 2,
            },
            {
                "tx_hash": "0xaaa111",
                "net_usd": None,  # Duplicate with null net
                "confirmed_gross_usd": 5.0,
                "gas_usd": 1.0,
                "block_number": 100,
                "swap_count": 2,
            },
            {
                "tx_hash": "0xbbb222",
                "net_usd": 5.0,
                "confirmed_gross_usd": 6.0,
                "gas_usd": 1.0,
                "block_number": 101,
                "swap_count": 2,
            },
        ]
        with basis_file.open("w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")

        metadata, valid_txs, invalid_txs, dup_count = load_basis(basis_file)
        self.assertEqual(dup_count, 2)
        self.assertEqual(len(valid_txs), 2)
        self.assertEqual(len(invalid_txs), 0)

        tx_map = {r["tx_hash"]: r["net_usd"] for r in valid_txs}
        self.assertAlmostEqual(tx_map["0xaaa111"], 25.0)
        self.assertAlmostEqual(tx_map["0xbbb222"], 5.0)

    def test_top50_finite_filtering_and_sorting(self) -> None:
        """Verifies NaN, Inf, -Inf, and null net_usd are quarantined, and valid txs sorted desc."""
        basis_file = self.test_dir / "basis_finite.jsonl"
        rows = [{"type": "metadata", "schema": "test"}]
        # Add 60 valid rows with known net values
        for i in range(1, 61):
            rows.append({
                "tx_hash": f"0xvalid_{i:03d}",
                "net_usd": float(i),
                "confirmed_gross_usd": float(i + 1),
                "gas_usd": 1.0,
                "swap_count": 2,
                "block_number": 1000 + i,
            })
        # Add non-finite and null rows
        rows.append({"tx_hash": "0xnull", "net_usd": None, "confirmed_gross_usd": 1.0})
        rows.append({"tx_hash": "0xnan", "net_usd": float("nan"), "confirmed_gross_usd": 1.0})
        rows.append({"tx_hash": "0xinf", "net_usd": float("inf"), "confirmed_gross_usd": 1.0})
        rows.append({"tx_hash": "0xneginf", "net_usd": float("-inf"), "confirmed_gross_usd": 1.0})

        with basis_file.open("w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")

        metadata, valid_txs, invalid_txs, dup_count = load_basis(basis_file)
        self.assertEqual(len(valid_txs), 60)
        self.assertEqual(len(invalid_txs), 4)

        audit_res = compute_audit(
            metadata=metadata,
            valid_txs=valid_txs,
            invalid_txs=invalid_txs,
            dup_count=dup_count,
            evidence_map={},
            top_n=50,
        )

        top_slice = audit_res["top_sample"]
        self.assertEqual(top_slice["top_n"], 50)
        # Top 1 should have net_usd = 60.0, Top 50 should have net_usd = 11.0
        self.assertAlmostEqual(top_slice["max_net_usd"], 60.0)
        self.assertAlmostEqual(top_slice["min_net_usd"], 11.0)
        expected_top50_sum = sum(range(11, 61))
        self.assertAlmostEqual(top_slice["top_net_sum"], float(expected_top50_sum))

    def test_null_net_usd_quarantine(self) -> None:
        """Verifies missing net_usd is isolated into invalid_txs and never assumed 0."""
        basis_file = self.test_dir / "basis_null.jsonl"
        rows = [
            {"type": "metadata", "schema": "test"},
            {"tx_hash": "0xtx1", "net_usd": 50.0, "swap_count": 2},
            {"tx_hash": "0xtx2", "net_usd": None, "swap_count": 2},
        ]
        with basis_file.open("w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")

        _, valid_txs, invalid_txs, _ = load_basis(basis_file)
        self.assertEqual(len(valid_txs), 1)
        self.assertEqual(len(invalid_txs), 1)
        self.assertEqual(invalid_txs[0]["tx_hash"], "0xtx2")

    def test_evidence_contradiction_revert_quarantine(self) -> None:
        """Verifies reverted transaction (receipt_status == 0) claiming mechanism is quarantined."""
        basis_file = self.test_dir / "basis_rev.jsonl"
        with basis_file.open("w", encoding="utf-8") as f:
            f.write(json.dumps({"tx_hash": "0xrev1", "net_usd": 100.0, "swap_count": 2}) + "\n")

        evidence_file = self.test_dir / "ev_rev.jsonl"
        with evidence_file.open("w", encoding="utf-8") as f:
            f.write(json.dumps({
                "tx_hash": "0xrev1",
                "receipt_status": 0,
                "mechanism_label": "LIQUIDATION",
                "liquidation_event_validated": True,
                "verified_protocol_identity": "AaveV3",
            }) + "\n")

        _, valid_txs, invalid_txs, dup_count = load_basis(basis_file)
        ev_map = load_evidence(evidence_file)
        audit_res = compute_audit(None, valid_txs, invalid_txs, dup_count, ev_map, top_n=1)

        tx = audit_res["classified_transactions"][0]
        self.assertEqual(tx["mechanism_label"], "UNKNOWN")
        self.assertEqual(tx["evidence_status"], "QUARANTINED")
        self.assertEqual(tx["unknown_reason"], "RECEIPT_STATUS_REVERTED")

    def test_evidence_contradiction_creation_block(self) -> None:
        """Verifies new pool claim where creation_block >= arb_block is quarantined."""
        basis_file = self.test_dir / "basis_pool.jsonl"
        with basis_file.open("w", encoding="utf-8") as f:
            f.write(json.dumps({"tx_hash": "0xpool1", "net_usd": 100.0, "swap_count": 2, "block_number": 500}) + "\n")

        evidence_file = self.test_dir / "ev_pool.jsonl"
        with evidence_file.open("w", encoding="utf-8") as f:
            f.write(json.dumps({
                "tx_hash": "0xpool1",
                "receipt_status": 1,
                "mechanism_label": "NEW_POOL",
                "creation_block": 600,  # Later than arb_block!
                "arb_block": 500,
            }) + "\n")

        _, valid_txs, invalid_txs, dup_count = load_basis(basis_file)
        ev_map = load_evidence(evidence_file)
        audit_res = compute_audit(None, valid_txs, invalid_txs, dup_count, ev_map, top_n=1)

        tx = audit_res["classified_transactions"][0]
        self.assertEqual(tx["mechanism_label"], "UNKNOWN")
        self.assertEqual(tx["evidence_status"], "QUARANTINED")
        self.assertIn("NOT_BEFORE_ARB", tx["unknown_reason"])

    def test_false_borrow_flashloan_isnt_liquidate(self) -> None:
        """Verifies transaction with FlashLoan event alone is NOT classified as Liquidation."""
        basis_file = self.test_dir / "basis_flash.jsonl"
        with basis_file.open("w", encoding="utf-8") as f:
            f.write(json.dumps({"tx_hash": "0xflash1", "net_usd": 80.0, "swap_count": 3}) + "\n")

        evidence_file = self.test_dir / "ev_flash.jsonl"
        with evidence_file.open("w", encoding="utf-8") as f:
            f.write(json.dumps({
                "tx_hash": "0xflash1",
                "receipt_status": 1,
                "mechanism_label": "LIQUIDATION",
                "event_evidence": [{"name": "FlashLoan", "pool": "0xaave"}],
                "verified_protocol_identity": "AaveV3",
                "liquidation_event_validated": False,  # No actual liquidation event!
            }) + "\n")

        _, valid_txs, invalid_txs, dup_count = load_basis(basis_file)
        ev_map = load_evidence(evidence_file)
        audit_res = compute_audit(None, valid_txs, invalid_txs, dup_count, ev_map, top_n=1)

        tx = audit_res["classified_transactions"][0]
        self.assertEqual(tx["mechanism_label"], "UNKNOWN")
        self.assertIn("FLASHLOAN_BORROW_IS_NOT_LIQUIDATION", tx["unknown_reason"])

    def test_new_token_name_isnt_lst(self) -> None:
        """Verifies token name/symbol containing 'LST' without rate proof is NOT classified as LST."""
        basis_file = self.test_dir / "basis_lst.jsonl"
        with basis_file.open("w", encoding="utf-8") as f:
            f.write(json.dumps({"tx_hash": "0xlst1", "net_usd": 70.0, "swap_count": 2}) + "\n")

        evidence_file = self.test_dir / "ev_lst.jsonl"
        with evidence_file.open("w", encoding="utf-8") as f:
            f.write(json.dumps({
                "tx_hash": "0xlst1",
                "receipt_status": 1,
                "mechanism_label": "LST_RATE_ARB",
                "token_symbols": ["WETH", "cbETH-LST"],  # Name has LST
                "lst_rate_proof": None,  # No rate proof!
            }) + "\n")

        _, valid_txs, invalid_txs, dup_count = load_basis(basis_file)
        ev_map = load_evidence(evidence_file)
        audit_res = compute_audit(None, valid_txs, invalid_txs, dup_count, ev_map, top_n=1)

        tx = audit_res["classified_transactions"][0]
        self.assertEqual(tx["mechanism_label"], "UNKNOWN")
        self.assertIn("TOKEN_NAME_OR_SYMBOL_IS_NOT_LST_RATE_PROOF", tx["unknown_reason"])

    def test_planted_evidence_flip(self) -> None:
        """Verifies classification flips from UNKNOWN -> VERIFIED -> UNKNOWN (when contradicted)."""
        tx_row = {
            "tx_hash": "0xflip1",
            "net_usd": 120.0,
            "confirmed_gross_usd": 121.0,
            "gas_usd": 1.0,
            "block_number": 800,
            "swap_count": 2,
        }
        # Step 1: No evidence -> UNKNOWN
        audit_step1 = compute_audit(None, [tx_row], [], 0, {}, top_n=1)
        self.assertEqual(audit_step1["classified_transactions"][0]["mechanism_label"], "UNKNOWN")
        self.assertEqual(audit_step1["conservation"]["n_unknown"], 1)
        self.assertEqual(audit_step1["conservation"]["n_known"], 0)

        # Step 2: Valid liquidation evidence -> flips to LIQUIDATION
        valid_ev = {
            "tx_hash": "0xflip1",
            "receipt_status": 1,
            "mechanism_label": "LIQUIDATION",
            "liquidation_event_validated": True,
            "verified_protocol_identity": "MorphoBlue",
            "event_evidence": [{"name": "Liquidate"}],
        }
        audit_step2 = compute_audit(None, [tx_row], [], 0, {"0xflip1": valid_ev}, top_n=1)
        tx_s2 = audit_step2["classified_transactions"][0]
        self.assertEqual(tx_s2["mechanism_label"], "LIQUIDATION")
        self.assertEqual(tx_s2["evidence_status"], "VERIFIED")
        self.assertEqual(audit_step2["conservation"]["n_known"], 1)
        self.assertEqual(audit_step2["conservation"]["n_unknown"], 0)

        # Step 3: Valid new pool evidence -> flips to NEW_POOL
        valid_np_ev = {
            "tx_hash": "0xflip1",
            "receipt_status": 1,
            "mechanism_label": "NEW_POOL",
            "creation_block": 750,
            "arb_block": 800,
            "samepool_validated": True,
        }
        audit_step3 = compute_audit(None, [tx_row], [], 0, {"0xflip1": valid_np_ev}, top_n=1)
        tx_s3 = audit_step3["classified_transactions"][0]
        self.assertEqual(tx_s3["mechanism_label"], "NEW_POOL")
        self.assertEqual(tx_s3["evidence_details"]["explicit_age_blocks"], 50)

        # Step 4: Valid LST evidence -> flips to LST_RATE_ARB
        valid_lst_ev = {
            "tx_hash": "0xflip1",
            "receipt_status": 1,
            "mechanism_label": "LST_RATE_ARB",
            "lst_rate_proof": {"exchange_rate": 1.034, "deviation_bps": 25},
        }
        audit_step4 = compute_audit(None, [tx_row], [], 0, {"0xflip1": valid_lst_ev}, top_n=1)
        tx_s4 = audit_step4["classified_transactions"][0]
        self.assertEqual(tx_s4["mechanism_label"], "LST_RATE_ARB")

        # Step 5: Contradicted evidence (receipt failed) -> flips back to UNKNOWN
        contradicted_ev = dict(valid_ev)
        contradicted_ev["receipt_status"] = 0
        audit_step5 = compute_audit(None, [tx_row], [], 0, {"0xflip1": contradicted_ev}, top_n=1)
        tx_s5 = audit_step5["classified_transactions"][0]
        self.assertEqual(tx_s5["mechanism_label"], "UNKNOWN")
        self.assertEqual(tx_s5["evidence_status"], "QUARANTINED")

    def test_mechanism_conservation_and_structural_overlap(self) -> None:
        """Verifies mutually exclusive mechanism conservation and explicit structural overlap."""
        tx1 = {
            "tx_hash": "0xa1",
            "net_usd": 40.0,
            "confirmed_gross_usd": 41.0,
            "gas_usd": 1.0,
            "swap_count": 3,
            "touches_hooked": True,
            "all_legs_in_watchlist": False,
            "pool_details": {
                "0xp1": {"token0": "0xt1", "token1": "0xt2", "fee": 500, "venue": "v3"},
                "0xp2": {"token0": "0xt2", "token1": "0xt1", "fee": 3000, "venue": "v3"},
            },
        }
        tx2 = {
            "tx_hash": "0xa2",
            "net_usd": 60.0,
            "confirmed_gross_usd": 61.0,
            "gas_usd": 1.0,
            "swap_count": 2,
            "touches_hooked": False,
            "all_legs_in_watchlist": True,
            "pool_details": {},
        }
        ev_map = {
            "0xa1": {
                "tx_hash": "0xa1",
                "receipt_status": 1,
                "liquidation_event_validated": True,
                "verified_protocol_identity": "MorphoBlue",
            }
        }

        audit_res = compute_audit(None, [tx1, tx2], [], 0, ev_map, top_n=2)
        cons = audit_res["conservation"]
        self.assertTrue(cons["count_conserved"])
        self.assertTrue(cons["net_conserved"])
        self.assertEqual(cons["n_known"], 1)
        self.assertEqual(cons["n_unknown"], 1)
        self.assertAlmostEqual(cons["sum_known_net"], 40.0)
        self.assertAlmostEqual(cons["sum_unknown_net"], 60.0)

        # Check structural overlaps
        overlaps = audit_res["structural_overlaps"]
        self.assertEqual(overlaps["3-leg"]["count"], 1)
        self.assertEqual(overlaps["2-leg"]["count"], 1)
        self.assertEqual(overlaps["touches_hooked"]["count"], 1)
        self.assertEqual(overlaps["crossfee"]["count"], 1)
        self.assertEqual(overlaps["outside_wl"]["count"], 1)

    def test_sample_degeneracy_detection(self) -> None:
        """Verifies mechanism categories with 0 < n < threshold are flagged as DEGENERATE."""
        tx1 = {"tx_hash": "0xd1", "net_usd": 50.0, "swap_count": 2}
        ev_map = {
            "0xd1": {
                "tx_hash": "0xd1",
                "receipt_status": 1,
                "liquidation_event_validated": True,
                "verified_protocol_identity": "MorphoBlue",
            }
        }
        audit_res = compute_audit(None, [tx1], [], 0, ev_map, top_n=1, min_sample_threshold=5)
        degen = audit_res["degeneracies"]
        self.assertEqual(len(degen), 1)
        self.assertEqual(degen[0]["mechanism"], "LIQUIDATION")
        self.assertEqual(degen[0]["status"], "DEGENERATE")

    def test_real_top50_execution(self) -> None:
        """Runs end-to-end audit on actual T005_basis.jsonl if present."""
        basis_path = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl")
        if not basis_path.exists():
            self.skipTest("Real T005_basis.jsonl not found in environment.")

        out_dir = self.test_dir / "real_top50_out"
        res = run_audit(
            basis_path=basis_path,
            evidence_path=None,
            out_dir=out_dir,
            top_n=50,
        )

        self.assertEqual(res["top_sample"]["top_n"], 50)
        self.assertEqual(len(res["classified_transactions"]), 50)
        self.assertTrue((out_dir / "t006d_top50_audit.json").exists())
        self.assertTrue((out_dir / "t006d_top50_audit.md").exists())
        self.assertTrue(res["conservation"]["count_conserved"])
        self.assertTrue(res["conservation"]["net_conserved"])
        self.assertAlmostEqual(res["top_sample"]["top_net_sum"], 901.8164921309315, places=4)


if __name__ == "__main__":
    unittest.main()
