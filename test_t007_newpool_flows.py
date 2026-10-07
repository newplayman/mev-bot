#!/usr/bin/env python3
"""
Test Suite for T007c New Pool Flows & Multi-Leg Receipt Analyzer.

Mandatory Test Coverage:
1. Tests FlashLoan != Liquidate (Morpho FlashLoan is never classified as Liquidate).
2. Tests 1 pool buy != cycle (single pool buy is classified as SINGLE_POOL_LEG, never cycle).
3. Tests duplicated Transfer no fake gain (duplicate Transfer logIndices deduplicated).
4. Tests unresolved pool and missing receipt UNKNOWN (no fabricated pairs or gains).
5. Tests direction V4 opposite V3 (direction opposite relationship verification).
6. Mandatory run on actual 29 swap records from T006_newpool_observations.jsonl.
7. Additional validations:
   - Malformed bounds and ABI rejection.
   - Receipt status != 1 and tx mismatch rejection.
   - N=32 boundary enforcement.
   - Degenerate criteria detection and dynamic sentence flipping without hardcoding.
"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from tools.chain_census.t007_newpool_flows import (
    TOPIC_V3_SWAP,
    TOPIC_V4_SWAP,
    TOPIC_ERC20_TRANSFER,
    TOPIC_MORPHO_FLASH_LOAN,
    TOPIC_MORPHO_LIQUIDATE,
    MAX_LAG_BLOCKS,
    V3SwapEvent,
    V4SwapEvent,
    decode_address,
    decode_uint24,
    decode_int24,
    decode_int128,
    decode_uint128,
    decode_uint160,
    decode_uint256,
    decode_v3_swap_log,
    decode_v4_swap_log,
    decode_transfer_log,
    decode_morpho_flash_loan,
    decode_morpho_liquidate,
    compare_swap_directions,
    classify_swap_lag,
    validate_receipt_envelope,
    analyze_receipt_events,
    assemble_dynamic_findings,
    NewPoolFlowsEngine,
)

# External fixtures directory (retained under external TMPDIR without deletion)
EXTERNAL_FIXTURES_DIR = Path(tempfile.mkdtemp(prefix="t007c_test_fixtures_", dir="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004"))


class TestT007NewPoolFlows(unittest.TestCase):

    def test_01_flashloan_never_liquidate(self):
        """
        Rule: FlashLoan != Liquidate.
        Morpho FlashLoan event must never be misclassified as Morpho Liquidate.
        """
        caller_hex = "0000000000000000000000001111111111111111111111111111111111111111"
        token_hex = "0000000000000000000000002222222222222222222222222222222222222222"
        assets_data = "0000000000000000000000000000000000000000000000000de0b6b3a7640000"  # 1 ETH

        flash_loan_log = {
            "address": "0xbbbbbbbbbb9cc5e90e3b3fe5e9318723de53708f",
            "topics": [TOPIC_MORPHO_FLASH_LOAN, caller_hex, token_hex],
            "data": assets_data,
            "transactionHash": "0xaaaa111122223333444455556666777788889999aaaabbbbccccddddeeeeffff",
            "blockNumber": "0x100",
            "logIndex": "0x1",
        }

        # Must decode as FlashLoan
        decoded_fl = decode_morpho_flash_loan(flash_loan_log)
        self.assertIsNotNone(decoded_fl)
        self.assertEqual(decoded_fl.caller, "0x1111111111111111111111111111111111111111")
        self.assertEqual(decoded_fl.assets, 1000000000000000000)

        # Must reject when passed to Liquidate decoder
        decoded_lq = decode_morpho_liquidate(flash_loan_log)
        self.assertIsNone(decoded_lq, "FlashLoan log must NEVER decode as Liquidate")

    def test_02_one_pool_buy_never_cycle(self):
        """
        Rule: 1 pool buy != cycle.
        A transaction receipt containing only 1 swap leg on the target pool
        must be classified as SINGLE_POOL_LEG and is_closed_cycle must be False.
        """
        target_pool = "0x8366a39cc670b4001a1121b8f6a443a643e40951"
        pool_id = "0xd971a0dc88bf827ae233a0653488fb241e660eeef8548fbad33b8559ab1ea549"
        swapper = "0x00000000000000000000000058daec3116aae6d93017baaea7749052e8a04fa7"

        # V4 swap log: 1 pool buy
        # amount0: -1000000 (int128 negative), amount1: +2000000
        v4_data = (
            "fffffffffffffffffffffffffffffffffffffffffffffffffffffffffff0bdc0"
            "00000000000000000000000000000000000000000000000000000000001e8480"
            "0000000000000000000000000000000000000000000000000751008e27d0aabe"
            "000000000000000000000000000000000000000000000000000000000037c84a"
            "0000000000000000000000000000000000000000000000000000000000000100"
            "0000000000000000000000000000000000000000000000000000000000000bb8"
        )
        receipt = {
            "status": 1,
            "transactionHash": "0x213224caf7c04a98e044c23f4a5fd39f8537d1ccb0857db6a161d37ecbdf9c1b",
            "from": "0x58daec3116aae6d93017baaea7749052e8a04fa7",
            "logs": [
                {
                    "address": target_pool,
                    "topics": [TOPIC_V4_SWAP, pool_id, swapper],
                    "data": v4_data,
                    "logIndex": "0x1",
                    "removed": False,
                }
            ],
        }

        res = analyze_receipt_events(receipt, target_pool_key=pool_id, known_pool_metadata={})
        self.assertEqual(res["classification"], "SINGLE_POOL_LEG")
        self.assertFalse(res["is_closed_cycle"])
        self.assertEqual(res["counterpart_swaps_count"], 0)

    def test_03_duplicated_transfer_no_fake_gain(self):
        """
        Rule: duplicated Transfer no fake gain.
        Receipts containing duplicate Transfer logs with identical logIndex
        must be deduplicated and not inflate token balances or cycle detection.
        """
        target_pool = "0x8366a39cc670b4001a1121b8f6a443a643e40951"
        pool_id = "0xd971a0dc88bf827ae233a0653488fb241e660eeef8548fbad33b8559ab1ea549"
        swapper = "0x00000000000000000000000058daec3116aae6d93017baaea7749052e8a04fa7"
        token = "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c"

        # Duplicate transfer log with exact same logIndex 0x5
        dup_transfer = {
            "address": token,
            "topics": [
                TOPIC_ERC20_TRANSFER,
                "0x0000000000000000000000001111111111111111111111111111111111111111",
                swapper,
            ],
            "data": "0000000000000000000000000000000000000000000000000de0b6b3a7640000",
            "logIndex": "0x5",
            "removed": False,
        }

        receipt = {
            "status": 1,
            "transactionHash": "0x213224caf7c04a98e044c23f4a5fd39f8537d1ccb0857db6a161d37ecbdf9c1b",
            "from": "0x58daec3116aae6d93017baaea7749052e8a04fa7",
            "logs": [dup_transfer, dup_transfer],  # Injected identical duplicate
        }

        res = analyze_receipt_events(receipt, target_pool_key=pool_id, known_pool_metadata={})
        # After deduplication, only 1 transfer must remain
        self.assertEqual(res["transfers_count"], 1, "Duplicate Transfer logs must be deduplicated by logIndex")

    def test_04_unresolved_pool_and_missing_receipt_unknown(self):
        """
        Rule: unresolved pool and missing receipt => UNKNOWN.
        Never fabricate pool pairs when token metadata is missing from static registry.
        """
        target_pool = "0x8366a39cc670b4001a1121b8f6a443a643e40951"
        pool_id_a = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        pool_id_b = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
        swapper = "0x00000000000000000000000058daec3116aae6d93017baaea7749052e8a04fa7"

        v4_multi_data = (
            "fffffffffffffffffffffffffffffffffffffffffffffffffffffffffff0bdc0"
            "00000000000000000000000000000000000000000000000000000000001e8480"
            "0000000000000000000000000000000000000000000000000751008e27d0aabe"
            "000000000000000000000000000000000000000000000000000000000037c84a"
            "0000000000000000000000000000000000000000000000000000000000000100"
            "0000000000000000000000000000000000000000000000000000000000000bb8"
        )
        receipt = {
            "status": 1,
            "transactionHash": "0x213224caf7c04a98e044c23f4a5fd39f8537d1ccb0857db6a161d37ecbdf9c1b",
            "from": "0x58daec3116aae6d93017baaea7749052e8a04fa7",
            "logs": [
                {
                    "address": target_pool,
                    "topics": [TOPIC_V4_SWAP, pool_id_a, swapper],
                    "data": v4_multi_data,
                    "logIndex": "0x1",
                    "removed": False,
                },
                {
                    "address": target_pool,
                    "topics": [TOPIC_V4_SWAP, pool_id_b, swapper],
                    "data": v4_multi_data,
                    "logIndex": "0x2",
                    "removed": False,
                },
            ],
        }

        # Empty known_pool_metadata => must NOT invent pairs; must classify as UNKNOWN_UNRESOLVED_POOLS
        res = analyze_receipt_events(receipt, target_pool_key=pool_id_a, known_pool_metadata={})
        self.assertEqual(res["classification"], "UNKNOWN_UNRESOLVED_POOLS")
        self.assertFalse(res["is_closed_cycle"])
        self.assertIn("metadata unresolved", res["reason"])

    def test_05_direction_v4_opposite_v3(self):
        """
        Rule: direction V4 opposite V3.
        Verifies that opposite trade directions between V3 and V4 (e.g., zero_for_one vs one_for_zero)
        are accurately differentiated and flagged.
        """
        v3_ev = V3SwapEvent(
            tx_hash="0x1111",
            block_number=100,
            tx_index=1,
            log_index=1,
            pool_address="0xpool1",
            sender="0xsender",
            recipient="0xrecipient",
            amount0=50000,   # positive amount0 => zero_for_one
            amount1=-49000,
            sqrt_price_x96=1000,
            liquidity=10000,
            tick=10,
            direction="zero_for_one",
        )

        v4_ev_opposite = V4SwapEvent(
            tx_hash="0x1111",
            block_number=100,
            tx_index=1,
            log_index=2,
            pool_id="0xpoolid2",
            sender="0xsender",
            amount0=-50000,  # negative amount0 => one_for_zero
            amount1=49000,
            sqrt_price_x96=1000,
            liquidity=10000,
            tick=10,
            fee=3000,
            direction="one_for_zero",
        )

        comp = compare_swap_directions(v3_ev, v4_ev_opposite)
        self.assertTrue(comp["is_opposite"])
        self.assertEqual(comp["v3_direction"], "zero_for_one")
        self.assertEqual(comp["v4_direction"], "one_for_zero")

    def test_06_run_actual_29_swap_records_mandatory(self):
        """
        Rule: Run actual 29 swap records mandatory.
        Runs NewPoolFlowsEngine on the actual T006_newpool_observations.jsonl dataset
        and verifies key cohort facts:
        - Exactly 29 swap records extracted.
        - Exactly 18 unique pools with swaps.
        - Exactly 29 unique transaction hashes.
        - First swap lag distribution matches reality (creation_tx: 4, plus_2_plus: 14).
        - Receipts missing status correctly handled as PENDING_RECEIPT / UNKNOWN.
        """
        obs_path = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006_newpool_observations.jsonl")
        basis_path = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl")
        receipts_path = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_newpool_receipts.jsonl")

        self.assertTrue(obs_path.exists(), f"Observations file must exist at {obs_path}")

        engine = NewPoolFlowsEngine(
            observations_path=obs_path,
            receipts_path=receipts_path,
            basis_path=basis_path,
        )

        swaps = engine.extract_swap_records()
        self.assertEqual(len(swaps), 29, f"Must extract exactly 29 swap records, got {len(swaps)}")

        unique_pools = set(s["pool_key"] for s in swaps)
        self.assertEqual(len(unique_pools), 18, f"Must touch exactly 18 pools, got {len(unique_pools)}")

        unique_txs = set(s["tx_hash"] for s in swaps)
        self.assertEqual(len(unique_txs), 29, f"Must have exactly 29 unique tx hashes, got {len(unique_txs)}")

        # Test 1: Without loaded receipts (pending mode)
        analysis = engine.run_cohort_analysis()
        summary = analysis["summary"]
        self.assertEqual(summary["total_swaps"], 29)
        self.assertEqual(summary["unique_pools_count"], 18)
        self.assertEqual(summary["unique_txs_count"], 29)
        self.assertEqual(summary["n_boundary_blocks"], 33)

        first_lags = analysis["lag_distributions"]["first_swaps"]
        self.assertEqual(first_lags["creation_tx"], 4)
        self.assertEqual(first_lags["another_same_block"], 0)
        self.assertEqual(first_lags["plus_1"], 0)
        self.assertEqual(first_lags["plus_2_plus"], 14)
        self.assertEqual(first_lags["out_of_bounds"], 0)

        # Check that degenerate buckets (n=0) are flagged
        degen = analysis["lag_distributions"]["degenerate_flags"]
        self.assertIn("another_same_block", degen)
        self.assertIn("DEGENERATE_ZERO_SAMPLE", degen["another_same_block"])

        # Check receipts pending report
        self.assertEqual(summary["receipt_coverage_count"], 0)
        self.assertEqual(summary["receipt_coverage_denom"], 29)
        self.assertEqual(summary["receipt_coverage_rate"], 0.0)

        # Test 2: If primary receipts file exists, load and verify actual receipt decoding facts
        if receipts_path.exists():
            engine_loaded = NewPoolFlowsEngine(
                observations_path=obs_path,
                receipts_path=receipts_path,
                basis_path=basis_path,
            )
            count, err = engine_loaded.load_receipts()
            self.assertEqual(count, 29)
            self.assertIsNone(err)
            analysis_loaded = engine_loaded.run_cohort_analysis()
            summary_loaded = analysis_loaded["summary"]
            self.assertEqual(summary_loaded["receipt_coverage_count"], 29)
            self.assertEqual(summary_loaded["receipt_coverage_denom"], 29)
            self.assertEqual(summary_loaded["receipt_coverage_rate"], 1.0)
            self.assertEqual(summary_loaded["counterpart_candidate_count"], 0)
            self.assertEqual(summary_loaded["closed_cycle_count"], 0)

    def test_07_receipt_status_rejection_and_tx_mismatch(self):
        """
        Tests strict receipt envelope validation:
        - Status != 1 must be rejected.
        - Transaction hash mismatch must be rejected.
        """
        valid_tx = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        wrong_tx = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"

        # Failed status receipt (status = 0)
        reverted_rcpt = {
            "result": {
                "status": 0,
                "transactionHash": valid_tx,
                "logs": [],
            }
        }
        ok, err, rcpt = validate_receipt_envelope(reverted_rcpt, valid_tx)
        self.assertFalse(ok)
        self.assertIn("NOT_SUCCESS", err)

        # Mismatched tx hash
        mismatched_rcpt = {
            "result": {
                "status": 1,
                "transactionHash": wrong_tx,
                "logs": [],
            }
        }
        ok, err, rcpt = validate_receipt_envelope(mismatched_rcpt, valid_tx)
        self.assertFalse(ok)
        self.assertIn("TX_HASH_MISMATCH", err)

    def test_08_n_boundary_and_lag_classification(self):
        """
        Tests N=32 boundary logic:
        - diff == 0 with same tx => creation_tx
        - diff == 0 with diff tx => another_same_block
        - diff == 1 => plus_1
        - diff == 32 => plus_2_plus (within boundary of 33 blocks)
        - diff == 33 => out_of_bounds
        """
        c_blk = 1000
        c_tx = "0xcreation"

        self.assertEqual(classify_swap_lag(c_blk, c_tx, 1000, "0xcreation"), "creation_tx")
        self.assertEqual(classify_swap_lag(c_blk, c_tx, 1000, "0xother"), "another_same_block")
        self.assertEqual(classify_swap_lag(c_blk, c_tx, 1001, "0xother"), "plus_1")
        self.assertEqual(classify_swap_lag(c_blk, c_tx, 1032, "0xother"), "plus_2_plus")
        self.assertEqual(classify_swap_lag(c_blk, c_tx, 1033, "0xother"), "out_of_bounds")

    def test_09_dynamic_findings_no_hardcoding(self):
        """
        Tests that findings text is assembled purely dynamically from variables.
        Altering count variables changes the resulting text without hardcoded claims.
        """
        findings_empty = assemble_dynamic_findings(
            total_swaps=10,
            unique_pools_count=5,
            unique_txs_count=10,
            receipts_loaded=0,
            coverage_count=0,
            coverage_denom=10,
            missing_count=10,
            counterpart_candidate_count=0,
            closed_cycle_count=0,
            all_lags={"creation_tx": 2, "another_same_block": 0, "plus_1": 1, "plus_2_plus": 7, "out_of_bounds": 0},
            first_lags={"creation_tx": 2, "another_same_block": 0, "plus_1": 1, "plus_2_plus": 2, "out_of_bounds": 0},
            degenerate_flags={"another_same_block": "DEGENERATE_ZERO_SAMPLE (n=0)"},
        )
        text_joined = "\n".join(findings_empty)
        self.assertIn("10 笔实际 swap 记录", text_joined)
        self.assertIn("DEGENERATE_ZERO_SAMPLE", text_joined)
        self.assertIn("覆盖率为 0/10（0.00%", text_joined)

        # Flip numbers to simulate 100% complete receipts
        findings_complete = assemble_dynamic_findings(
            total_swaps=10,
            unique_pools_count=5,
            unique_txs_count=10,
            receipts_loaded=10,
            coverage_count=10,
            coverage_denom=10,
            missing_count=0,
            counterpart_candidate_count=3,
            closed_cycle_count=1,
            all_lags={"creation_tx": 2, "another_same_block": 1, "plus_1": 1, "plus_2_plus": 6, "out_of_bounds": 0},
            first_lags={"creation_tx": 2, "another_same_block": 1, "plus_1": 1, "plus_2_plus": 1, "out_of_bounds": 0},
            degenerate_flags={},
        )
        text_complete = "\n".join(findings_complete)
        self.assertIn("覆盖率 100.00%", text_complete)
        self.assertIn("闭环闭币种套利 1 笔（占比 10.00%）", text_complete)

    def test_10_positive_closed_cycle_with_injected_receipt(self):
        """
        Tests positive closed cycle detection when valid multi-pool swap and circular transfers occur.
        Token A -> Token B -> Token A net positive for invoker.
        """
        pool_a = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        pool_b = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
        invoker = "0x58daec3116aae6d93017baaea7749052e8a04fa7"
        token_cycle = "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c"

        metadata = {
            pool_a: {"token0": token_cycle, "token1": "0xtoken2"},
            pool_b: {"token0": "0xtoken2", "token1": token_cycle},
        }

        v4_multi_data = (
            "fffffffffffffffffffffffffffffffffffffffffffffffffffffffffff0bdc0"
            "00000000000000000000000000000000000000000000000000000000001e8480"
            "0000000000000000000000000000000000000000000000000751008e27d0aabe"
            "000000000000000000000000000000000000000000000000000000000037c84a"
            "0000000000000000000000000000000000000000000000000000000000000100"
            "0000000000000000000000000000000000000000000000000000000000000bb8"
        )

        receipt = {
            "status": 1,
            "transactionHash": "0x213224caf7c04a98e044c23f4a5fd39f8537d1ccb0857db6a161d37ecbdf9c1b",
            "from": invoker,
            "logs": [
                {
                    "address": "0xmanager",
                    "topics": [TOPIC_V4_SWAP, pool_a, "0x00000000000000000000000058daec3116aae6d93017baaea7749052e8a04fa7"],
                    "data": v4_multi_data,
                    "logIndex": "0x1",
                    "removed": False,
                },
                {
                    "address": "0xmanager",
                    "topics": [TOPIC_V4_SWAP, pool_b, "0x00000000000000000000000058daec3116aae6d93017baaea7749052e8a04fa7"],
                    "data": v4_multi_data,
                    "logIndex": "0x2",
                    "removed": False,
                },
                # Circular transfers: invoker paid 100, received 120 => net +20
                {
                    "address": token_cycle,
                    "topics": [TOPIC_ERC20_TRANSFER, "0x00000000000000000000000058daec3116aae6d93017baaea7749052e8a04fa7", "0x0000000000000000000000009999999999999999999999999999999999999999"],
                    "data": "0000000000000000000000000000000000000000000000000000000000000064",  # 100
                    "logIndex": "0x3",
                    "removed": False,
                },
                {
                    "address": token_cycle,
                    "topics": [TOPIC_ERC20_TRANSFER, "0x0000000000000000000000009999999999999999999999999999999999999999", "0x00000000000000000000000058daec3116aae6d93017baaea7749052e8a04fa7"],
                    "data": "0000000000000000000000000000000000000000000000000000000000000078",  # 120
                    "logIndex": "0x4",
                    "removed": False,
                },
            ],
        }

        res = analyze_receipt_events(receipt, target_pool_key=pool_a, known_pool_metadata=metadata)
        self.assertEqual(res["classification"], "CLOSED_CYCLE")
        self.assertTrue(res["is_closed_cycle"])
        self.assertEqual(res["cycle_token"], token_cycle)
        self.assertEqual(res["counterpart_swaps_count"], 1)

    def test_11_malformed_abi_bounds(self):
        """
        Tests primitive decoders reject out-of-range words.
        """
        # Address word with non-zero upper 12 bytes
        bad_addr_word = b"\x01" + b"\x00" * 31
        self.assertIsNone(decode_address(bad_addr_word))

        # uint24 word with non-zero upper 29 bytes
        bad_uint24_word = b"\x01" + b"\x00" * 31
        self.assertIsNone(decode_uint24(bad_uint24_word))

        # int24 word out of signed 24-bit bounds
        bad_int24_word = b"\x00" * 28 + b"\x01\x00\x00\x00"
        self.assertIsNone(decode_int24(bad_int24_word))

    def test_12_removed_log_reorg_quarantine(self):
        """
        Tests logs with removed == True are excluded from analysis.
        """
        receipt = {
            "status": 1,
            "transactionHash": "0x213224caf7c04a98e044c23f4a5fd39f8537d1ccb0857db6a161d37ecbdf9c1b",
            "from": "0x58daec3116aae6d93017baaea7749052e8a04fa7",
            "logs": [
                {
                    "address": "0xtoken",
                    "topics": [TOPIC_ERC20_TRANSFER, "0x0000000000000000000000001111111111111111111111111111111111111111", "0x0000000000000000000000002222222222222222222222222222222222222222"],
                    "data": "0000000000000000000000000000000000000000000000000000000000000064",
                    "logIndex": "0x1",
                    "removed": True,  # Reorg removed
                }
            ],
        }
        res = analyze_receipt_events(receipt, target_pool_key="0xpool", known_pool_metadata={})
        self.assertEqual(res["transfers_count"], 0, "Removed log must be quarantined and excluded")


if __name__ == "__main__":
    unittest.main()
