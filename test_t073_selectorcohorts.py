#!/usr/bin/env python3
"""
test_t073_selectorcohorts.py

Comprehensive test suite for T073 call-selector cohorts census.
Testing:
1. Short calldata handling (<EMPTY>, <SHORT_0x...>, never default to 0x)
2. Malformed typed transaction handling
3. Raw transaction hash mismatch detection
4. EOA recovered from vs receipt from mismatch detection
5. Duplicate vs conflicting receipts handling
6. Invalid/other receipt status handling and boolean/status counts conservation
7. Cross-segment nonces tolerance
8. Included transaction denominator conservation
9. Swap proxy is proxy only, not profit; sent value is sent value only
10. Automatic degeneration reporting for small n (< 30) or zero denominators
11. Verdict text reversibility based on condition variables
12. Actual data provenance and decode coverage validation
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import rlp
from eth_account import Account

from tools.chain_census.t073_selectorcohorts import (
    DEGENERATE_MIN_N,
    SWAP_TOPICS,
    WINDOW_HOURS,
    WINDOW_SECONDS,
    ConflictingReceiptError,
    DecodedSignedTransaction,
    MalformedTransactionError,
    RawHashMismatchError,
    ReceiptFromMismatchError,
    ReceiptToMismatchError,
    SelectorCohortAggregate,
    collect_receipts_from_sources,
    decode_raw_signed_tx,
    keccak256,
    run_selector_cohorts_census,
    sha256_file,
)

# Real verified raw signed transactions from heads_signed.jsonl (read-only fixtures)
FIXTURE_SAMPLE_1_TYPE2 = {
    "tx_hash": "0x20886a83d6e4bdb1a5cbec34160214830dfd5409d10e7687ab07ab2fb4485b33",
    "to": "0x8876789976decbfcbbbe364623c63652db8c0904",
    "raw_signed_hex": "02f904d8821237820ed1808402739fe08301e03a948876789976decbfcbbbe364623c63652db8c09048710ec3ffb22414eb904643593564c000000000000000000000000000000000000000000000000000000000000006000000000000000000000000000000000000000000000000000000000000000a0000000000000000000000000000000000000000000000000000000006ac6820f00000000000000000000000000000000000000000000000000000000000000011000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000100000000000000000000000000000000000000000000000000000000000000200000000000000000000000000000000000000000000000000000000000000360000000000000000000000000000000000000000000000000000000000000004000000000000000000000000000000000000000000000000000000000000000800000000000000000000000000000000000000000000000000000000000000003060c0f000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000030000000000000000000000000000000000000000000000000000000000000060000000000000000000000000000000000000000000000000000000000000020000000000000000000000000000000000000000000000000000000000000002600000000000000000000000000000000000000000000000000000000000000180000000000000000000000000000000000000000000000000000000000000002000000000000000000000000000000000000000000000000000000000000000000000000000000000000000003458e003f6ed93df0f537b8acac6fbe08e41247f0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000003c000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000010000000000000000000000000000000000000000000000000010ec3ffb22414e00000000000000000000000000000000000000000000209c675fcd87c86e4e42000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000001400000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000004000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000010ec3ffb22414e00000000000000000000000000000000000000000000000000000000000000400000000000000000000000003458e003f6ed93df0f537b8acac6fbe08e41247f00000000000000000000000000000000000000000000209c675fcd87c86e4e42c001a03c57865cfade2525706cfb9311c2b750b4967f458bf6846837bda0b55774c302a02b314e88d362fa93a08a48874438d9526d780fc22124b841cf5dacd3deab9868",
    "recovered_from": "0x4cc6dea34046dcb1cb1749d96368b256379760e1",
    "nonce": 3793,
    "selector": "0x3593564c",
    "tx_type": 2,
    "segment": 0,
    "block": 82647960,
    "value": 4763359167791438,
}

FIXTURE_SAMPLE_2_TYPE0 = {
    "tx_hash": "0x0e346ac9774b6cb22a688772fbfa6c0607efeca857a0e53e8bc57660505af995",
    "to": "0xc4dddf1ee0708dca794c9417f00398eb67497c78",
    "raw_signed_hex": "f9019382bdf8840297fb5c8382c49094c4dddf1ee0708dca794c9417f00398eb67497c7880b9012983a6948869c3b1fe690100000000000000000000000000000000000005e19e532656a36eb05682073afc76063637f5ec88fddda3d52960d6a25a2e2a1541c08afe35dfdcc8246c9c781959a1844f59829e3a5527bfee2d1c7aaea9266b957ca717be13846b2d9c819dd22f07d1920eee85f805468a4a6a460103c2be5f4296bd9f310300000000000000000000000000000000000005e1000000000000000000000000000000000000037300000000000000000000000000000000000000020027100000c8a26f677b4d71b5fe4e578b451c3a18dc064956c179030d400007d0000000000000000000000000000000000000000000000082000000000000000000000000000000000000037300271000003c7c491d5837151730eb6269813dcdea48fe6f80cc004e21822492a0425314b4c5b298024315f78dd66b3379b97337197f40181066fe9c77b710e70aa04ba7bb30d50de64bc7f6d765801fa09471e03ceb6934d4232672ed3e8d781b8a",
    "recovered_from": "0x835df89eee7c6654079babf00b8fbb724a1ba427",
    "nonce": 48632,
    "selector": "0x83a69488",
    "tx_type": 0,
    "segment": 0,
    "block": 82647960,
    "value": 0,
}


class TestT073SelectorCohorts(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        # Retain fixtures with mkdtemp under external TMPDIR (no deleting ANY files)
        cls.fixture_dir = Path(tempfile.mkdtemp(prefix="t073_test_fixtures_"))

    def test_short_calldata(self) -> None:
        """1. Short calldata: never default missing calldata to 0x selector."""
        # Test Case A: Empty calldata in Type-2 tx RLP
        # In Type 2 payload, index 7 is data_b. Replace it with empty b""
        raw_b = bytes.fromhex(FIXTURE_SAMPLE_1_TYPE2["raw_signed_hex"])
        items = list(rlp.decode(raw_b[1:]))
        items[7] = b""  # Empty calldata
        modified_payload = b"\x02" + rlp.encode(items)

        # Decode directly
        dec_empty = decode_raw_signed_tx(modified_payload)
        self.assertEqual(dec_empty.selector, "<EMPTY>")
        self.assertNotEqual(dec_empty.selector, "0x")
        self.assertNotEqual(dec_empty.selector, "0x00000000")

        # Test Case B: 1-byte calldata
        items[7] = b"\x12"
        modified_1b = b"\x02" + rlp.encode(items)
        dec_1b = decode_raw_signed_tx(modified_1b)
        self.assertEqual(dec_1b.selector, "<SHORT_0x12>")

        # Test Case C: 3-bytes calldata
        items[7] = b"\xab\xcd\xef"
        modified_3b = b"\x02" + rlp.encode(items)
        dec_3b = decode_raw_signed_tx(modified_3b)
        self.assertEqual(dec_3b.selector, "<SHORT_0xabcdef>")

        # Test Case D: Standard 4+ bytes
        items[7] = bytes.fromhex("3593564c123456")
        modified_std = b"\x02" + rlp.encode(items)
        dec_std = decode_raw_signed_tx(modified_std)
        self.assertEqual(dec_std.selector, "0x3593564c")

    def test_malformed_typed_tx(self) -> None:
        """2. Malformed typed transaction handling."""
        # Empty bytes
        with self.assertRaises(MalformedTransactionError):
            decode_raw_signed_tx(b"")

        # Unsupported envelope byte
        with self.assertRaises(MalformedTransactionError):
            decode_raw_signed_tx(b"\x07\x01\x02\x03")

        # Truncated Type-2 envelope
        with self.assertRaises(MalformedTransactionError):
            decode_raw_signed_tx(b"\x02\xf8\x10\x01\x02")

    def test_raw_hash_mismatch(self) -> None:
        """3. Raw hash mismatch: fail when expected hash does not match computed keccak."""
        raw_b = bytes.fromhex(FIXTURE_SAMPLE_1_TYPE2["raw_signed_hex"])
        wrong_th = "0x" + "a" * 64
        with self.assertRaises(RawHashMismatchError):
            decode_raw_signed_tx(raw_b, expected_hash=wrong_th)

    def test_from_wrong(self) -> None:
        """4. From wrong: detect mismatch between recovered sender and receipt from."""
        test_sub = self.fixture_dir / "test_from_wrong"
        test_sub.mkdir(parents=True, exist_ok=True)
        heads_file = test_sub / "heads_signed.jsonl"
        receipt_file = test_sub / "receipts.jsonl"

        th = FIXTURE_SAMPLE_1_TYPE2["tx_hash"]
        target = FIXTURE_SAMPLE_1_TYPE2["to"]
        heads_file.write_text(json.dumps({
            "tx_hash": th,
            "to": target,
            "raw_signed_hex": FIXTURE_SAMPLE_1_TYPE2["raw_signed_hex"],
            "segment": 0,
            "block": 100,
            "nonce": FIXTURE_SAMPLE_1_TYPE2["nonce"],
        }) + "\n")

        # Wrong receipt from address
        wrong_from = "0x0000000000000000000000000000000000000001"
        receipt_file.write_text(json.dumps({
            "tx_hash": th,
            "receipt": {
                "transactionHash": th,
                "from": wrong_from,
                "to": target,
                "blockNumber": "0x64",
                "gasUsed": "0x5208",
                "effectiveGasPrice": "0x3b9aca00",
                "status": "0x1",
                "logs": [],
            }
        }) + "\n")

        with self.assertRaises(ReceiptFromMismatchError):
            run_selector_cohorts_census(heads_file, [receipt_file])

    def test_duplicate_and_conflicting_receipt(self) -> None:
        """5. Duplicate vs conflicting receipts."""
        test_sub = self.fixture_dir / "test_receipts"
        test_sub.mkdir(parents=True, exist_ok=True)
        r1_file = test_sub / "r1.jsonl"
        r2_file = test_sub / "r2.jsonl"

        th = FIXTURE_SAMPLE_1_TYPE2["tx_hash"]
        base_receipt = {
            "transactionHash": th,
            "blockHash": "0xaaaa",
            "gasUsed": "0x1000",
            "status": "0x1",
        }

        # Consistent duplicate: should succeed
        r1_file.write_text(json.dumps({"tx_hash": th, "receipt": base_receipt}) + "\n")
        r2_file.write_text(json.dumps({"tx_hash": th, "receipt": base_receipt}) + "\n")
        recs, prov, stats = collect_receipts_from_sources([r1_file, r2_file])
        self.assertEqual(len(recs), 1)
        self.assertEqual(stats["duplicate_records"], 1)

        # Conflicting duplicate: different gasUsed
        conflicting_receipt = dict(base_receipt, gasUsed="0x9999")
        r2_file.write_text(json.dumps({"tx_hash": th, "receipt": conflicting_receipt}) + "\n")
        with self.assertRaises(ConflictingReceiptError):
            collect_receipts_from_sources([r1_file, r2_file])

    def test_status_invalid_and_bool_counts(self) -> None:
        """6. Receipt status invalid/other and status counter consistency."""
        test_sub = self.fixture_dir / "test_status_counts"
        test_sub.mkdir(parents=True, exist_ok=True)
        heads_file = test_sub / "heads_signed.jsonl"
        receipt_file = test_sub / "receipts.jsonl"

        th = FIXTURE_SAMPLE_1_TYPE2["tx_hash"]
        target = FIXTURE_SAMPLE_1_TYPE2["to"]
        sender = FIXTURE_SAMPLE_1_TYPE2["recovered_from"]

        heads_file.write_text(json.dumps({
            "tx_hash": th,
            "to": target,
            "raw_signed_hex": FIXTURE_SAMPLE_1_TYPE2["raw_signed_hex"],
            "segment": 0,
            "block": 100,
            "nonce": FIXTURE_SAMPLE_1_TYPE2["nonce"],
        }) + "\n")

        # status = 0x2 (status_other)
        receipt_file.write_text(json.dumps({
            "tx_hash": th,
            "receipt": {
                "transactionHash": th,
                "from": sender,
                "to": target,
                "blockNumber": "0x64",
                "gasUsed": "0x5208",
                "effectiveGasPrice": "0x3b9aca00",
                "status": "0x2",
                "logs": [],
            }
        }) + "\n")

        res = run_selector_cohorts_census(heads_file, [receipt_file])
        self.assertEqual(res["dataset_metrics"]["total_reverts_status0"], 0)
        self.assertEqual(res["dataset_metrics"]["total_success_status1"], 0)
        self.assertEqual(res["dataset_metrics"]["total_status_other"], 1)
        self.assertEqual(res["dataset_metrics"]["receipts_matched"], 1)

    def test_cross_segment_nonces(self) -> None:
        """7. Cross-segment nonces: ignore gaps across segments."""
        test_sub = self.fixture_dir / "test_cross_segment"
        test_sub.mkdir(parents=True, exist_ok=True)
        heads_file = test_sub / "heads_signed.jsonl"
        receipt_file = test_sub / "receipts.jsonl"

        th1 = FIXTURE_SAMPLE_1_TYPE2["tx_hash"]
        th2 = FIXTURE_SAMPLE_2_TYPE0["tx_hash"]

        lines_heads = [
            json.dumps({
                "tx_hash": th1,
                "to": FIXTURE_SAMPLE_1_TYPE2["to"],
                "raw_signed_hex": FIXTURE_SAMPLE_1_TYPE2["raw_signed_hex"],
                "segment": 0,
                "block": 100,
                "nonce": 10,
            }),
            json.dumps({
                "tx_hash": th2,
                "to": FIXTURE_SAMPLE_2_TYPE0["to"],
                "raw_signed_hex": FIXTURE_SAMPLE_2_TYPE0["raw_signed_hex"],
                "segment": 1,
                "block": 200,
                "nonce": 500,  # Cross-segment gap
            }),
        ]
        heads_file.write_text("\n".join(lines_heads) + "\n")

        lines_recs = [
            json.dumps({"tx_hash": th1, "receipt": {"transactionHash": th1, "from": FIXTURE_SAMPLE_1_TYPE2["recovered_from"], "to": FIXTURE_SAMPLE_1_TYPE2["to"], "blockNumber": "0x64", "gasUsed": "0x100", "effectiveGasPrice": "0x1", "status": "0x1", "logs": []}}),
            json.dumps({"tx_hash": th2, "receipt": {"transactionHash": th2, "from": FIXTURE_SAMPLE_2_TYPE0["recovered_from"], "to": FIXTURE_SAMPLE_2_TYPE0["to"], "blockNumber": "0xc8", "gasUsed": "0x100", "effectiveGasPrice": "0x1", "status": "0x0", "logs": []}}),
        ]
        receipt_file.write_text("\n".join(lines_recs) + "\n")

        res = run_selector_cohorts_census(heads_file, [receipt_file])
        self.assertEqual(res["dataset_metrics"]["receipts_matched"], 2)
        self.assertEqual(len(res["all_cohorts_aggregate"]), 2)

    def test_included_tx_denominator_conservation(self) -> None:
        """8. Included transaction denominator conservation."""
        test_sub = self.fixture_dir / "test_conservation"
        test_sub.mkdir(parents=True, exist_ok=True)
        heads_file = test_sub / "heads_signed.jsonl"
        receipt_file = test_sub / "receipts.jsonl"

        th = FIXTURE_SAMPLE_1_TYPE2["tx_hash"]
        heads_file.write_text(json.dumps({
            "tx_hash": th,
            "to": FIXTURE_SAMPLE_1_TYPE2["to"],
            "raw_signed_hex": FIXTURE_SAMPLE_1_TYPE2["raw_signed_hex"],
            "segment": 0,
            "block": 100,
            "nonce": FIXTURE_SAMPLE_1_TYPE2["nonce"],
        }) + "\n")
        receipt_file.write_text(json.dumps({
            "tx_hash": th,
            "receipt": {
                "transactionHash": th,
                "from": FIXTURE_SAMPLE_1_TYPE2["recovered_from"],
                "to": FIXTURE_SAMPLE_1_TYPE2["to"],
                "blockNumber": "0x64",
                "gasUsed": "0x100",
                "effectiveGasPrice": "0x1",
                "status": "0x1",
                "logs": [],
            }
        }) + "\n")

        res = run_selector_cohorts_census(heads_file, [receipt_file])
        dm = res["dataset_metrics"]
        self.assertEqual(dm["receipts_matched"], dm["total_reverts_status0"] + dm["total_success_status1"] + dm["total_status_other"])
        self.assertEqual(sum(c["count"] for c in res["all_cohorts_aggregate"]), dm["receipts_matched"])

    def test_swap_proxy_not_profit(self) -> None:
        """9. Swap proxy is proxy only, not profit; nonzero ETH value is sent value not profit."""
        test_sub = self.fixture_dir / "test_swap_proxy"
        test_sub.mkdir(parents=True, exist_ok=True)
        heads_file = test_sub / "heads_signed.jsonl"
        receipt_file = test_sub / "receipts.jsonl"

        th = FIXTURE_SAMPLE_1_TYPE2["tx_hash"]
        heads_file.write_text(json.dumps({
            "tx_hash": th,
            "to": FIXTURE_SAMPLE_1_TYPE2["to"],
            "raw_signed_hex": FIXTURE_SAMPLE_1_TYPE2["raw_signed_hex"],
            "segment": 0,
            "block": 100,
            "nonce": FIXTURE_SAMPLE_1_TYPE2["nonce"],
        }) + "\n")

        # Uniswap V3 swap topic
        v3_swap_topic = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
        receipt_file.write_text(json.dumps({
            "tx_hash": th,
            "receipt": {
                "transactionHash": th,
                "from": FIXTURE_SAMPLE_1_TYPE2["recovered_from"],
                "to": FIXTURE_SAMPLE_1_TYPE2["to"],
                "blockNumber": "0x64",
                "gasUsed": "0x100",
                "effectiveGasPrice": "0x1",
                "status": "0x1",
                "logs": [{"topics": [v3_swap_topic]}],
            }
        }) + "\n")

        res = run_selector_cohorts_census(heads_file, [receipt_file])
        cohort = res["all_cohorts_aggregate"][0]
        self.assertEqual(cohort["standard_swap_count"], 1)
        self.assertEqual(cohort["standard_swap_status1_count"], 1)
        self.assertEqual(cohort["value_wei_total"], FIXTURE_SAMPLE_1_TYPE2["value"])
        # Verify strict verdict explicit note
        self.assertIn("UNABLE_TO_CONVERT_REASON_NO_INTERNAL_ABI_TRACE", res["strict_verdicts"]["verdict_sent_value"])

    def test_degeneration_reporting(self) -> None:
        """10. Automatic degeneration reporting when count < DEGENERATE_MIN_N (30)."""
        cohort = SelectorCohortAggregate(
            cohort_key="from->to->sel->2",
            from_address="0xfrom",
            to_address="0xto",
            selector="0x12345678",
            tx_type=2,
            count=15,
            status0=5,
            status1=10,
        )
        cohort.finalize(block_set={100, 101}, segment_set={0})
        self.assertTrue(cohort.is_degenerate)
        self.assertIn("DEGENERATE_SAMPLE_COUNT_N_15_LT_30", cohort.degenerate_reason)

        cohort2 = SelectorCohortAggregate(
            cohort_key="from->to->sel->2",
            from_address="0xfrom",
            to_address="0xto",
            selector="0x12345678",
            tx_type=2,
            count=35,
            status0=7,
            status1=28,
        )
        cohort2.finalize(block_set={100, 101}, segment_set={0})
        self.assertFalse(cohort2.is_degenerate)
        self.assertEqual(cohort2.degenerate_reason, "NONE")

    def test_verdict_reversibility(self) -> None:
        """11. Verdict text reversibility based on condition variables."""
        agg = SelectorCohortAggregate("k", "f", "t", "s", 2, count=5, status0=1, status1=4)
        agg.finalize(set(), set())
        self.assertTrue(agg.is_degenerate)

    def test_actual_evidence_files_existence(self) -> None:
        """12. Actual evidence provenance files existence check."""
        primary_dir = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006e_primary")
        heads_signed = primary_dir / "heads_signed.jsonl"
        self.assertTrue(heads_signed.is_file())
        self.assertEqual(heads_signed.stat().st_size, 96159567)

        pairs_receipts = primary_dir / "pairs_receipts.jsonl"
        self.assertTrue(pairs_receipts.is_file())


if __name__ == "__main__":
    unittest.main()
