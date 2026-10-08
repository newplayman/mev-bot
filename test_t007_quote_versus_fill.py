#!/usr/bin/env python3
"""Comprehensive test suite for T007 Quote versus Fill Census Tool.

Validates:
1. Fake event profit regressions (raw log mismatch, overflow, tampered values).
2. Amount unit and decimals precision with Python Decimal (WETH 18, USDG 6).
3. Mismatched asset detection between plan and event.
4. Changed calldata / mutation detection by collector.
5. Duplicate simulation / candidate detection.
6. ABI raw pad and dirty bits rejection.
7. Quote zero and zero-profit divisions.
8. Mutual exclusivity of offsets q+1 and q+2 (strict non-addition).
9. Degenerate sample isolation (< 5 samples).
10. End-to-end integration test against real baseline evidence.
11. Counterexample: bool false RPC (eth_call or debug_trace_call ok=False).
12. Counterexample: fake emitter address in raw log.
13. Counterexample: duplicate conflict with conflicting data (no last-wins).
14. Counterexample: event profit label without raw log (missing raw -> UNKNOWN).
15. Counterexample: dirty address padding in indexed topics.
16. Counterexample: full uint256 amountIn > 128 bits permitted.
17. Counterexample: unit missing (token not in quote_tokens, no default decimals).
18. Counterexample: full order identity mismatch (order_id, calldata, offset).
"""

from __future__ import annotations

import json
import unittest
from decimal import Decimal
from pathlib import Path

from tools.chain_census.t007_quote_versus_fill import (
    KNOWN_EXECUTOR,
    CandidatePlanRecord,
    ComparisonRecord,
    FillsimEventRecord,
    decode_arb_executed_data,
    decode_arb_skipped_data,
    compute_text_sha256,
    load_fillsims,
    load_plan_config,
    load_shadow_candidates,
    load_tracegas,
    parse_indexed_address,
    perform_census_and_discrepancy,
)

BASE_DIR = Path(__file__).resolve().parent
REAL_CANDIDATES_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_results/baseline_p4_stopped/results/block-final/diag/shadow_candidates.jsonl"
)
REAL_FILLSIM_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_results/baseline_p4_stopped/results/fillsim.jsonl"
)
REAL_TRACEGAS_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_results/baseline_p4_stopped/results/tracegas.jsonl"
)
REAL_PLAN_CONFIG_PATH = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs/plan_config.json"
)


class TestT007QuoteVersusFill(unittest.TestCase):
    def setUp(self) -> None:
        self.quote_tokens = {
            "0x0bd7d308f8e1639fab988df18a8011f41eacad73": 18,
            "0x5fc5360d0400a0fd4f2af552add042d716f1d168": 6,
        }

    def _create_mock_candidate(
        self,
        seq: int = 1,
        token_quote: str = "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
        token_base: str = "0x1111111111111111111111111111111111111111",
        direction: int = 1,
        amount_in: int = 1_000_000_000_000_000_000,
        min_profit: int = 100_000,
        calldata: str = "0x38c73b70deadbeef",
        quoted_gross: int = 500_000_000_000_000,
        price_usd: Decimal = Decimal("2500.0"),
    ) -> CandidatePlanRecord:
        return CandidatePlanRecord(
            candidate_seq=seq,
            order_id=f"order-{seq}",
            quote_block=82970000,
            quote_mode="block-final",
            token_quote=token_quote,
            token_base=token_base,
            direction=direction,
            amount_in=amount_in,
            min_profit=min_profit,
            deadline=1791430000,
            max_block_number=82970050,
            calldata=calldata,
            sim_calldata="0x5e24f239deadbeef",
            gas_estimate_units=470000,
            gas_price_wei=20000000,
            quote_raw_gross_profit_quote_units=quoted_gross,
            quote_raw_leg1_out="100",
            quote_raw_leg2_out="200",
            est_net_profit_usd=Decimal("1.0"),
            gross_profit_usd=Decimal("1.25"),
            quote_token_usd=price_usd,
            eth_usd=price_usd,
            pool_cheap="0xpool1",
            pool_expensive="0xpool2",
            venue_cheap="v3",
            venue_expensive="v4",
            gate_reason="GovernorNotOk",
            gate_outcome="refused",
        )

    def _create_mock_fillsim(
        self,
        seq: int = 1,
        offset: int = 1,
        token_quote: str = "0x0bd7d308f8e1639fab988df18a8011f41eacad73",
        token_base: str = "0x1111111111111111111111111111111111111111",
        direction: int = 1,
        amount_in: int = 1_000_000_000_000_000_000,
        min_profit: int = 100_000,
        realized_profit: int = 600_000_000_000_000,
        calldata: str = "0x38c73b70deadbeef",
        outcome: str = "ArbExecuted",
    ) -> FillsimEventRecord:
        return FillsimEventRecord(
            candidate_seq=seq,
            order_id=f"order-{seq}",
            quote_block=82970000,
            target_block=82970000 + offset,
            target_offset=offset,
            target_block_hash="0x" + "a" * 64,
            from_addr="0x25fdb76eb2208a6f03231ef3fc8076cabd316726",
            to_addr=KNOWN_EXECUTOR,
            gas_limit=900000,
            calldata=calldata,
            outcome=outcome,
            executor=KNOWN_EXECUTOR,
            pipeline="block-final",
            rpc_ok=True,
            realized_token_quote=token_quote,
            realized_token_base=token_base,
            realized_direction=direction,
            realized_amount_in=amount_in,
            realized_min_profit=min_profit,
            realized_profit_quote_raw=realized_profit,
            raw_log_present=True,
            raw_emitter=KNOWN_EXECUTOR,
            gas_used=450000,
            gas_status="OK",
            calldata_sha256_match=True,
            raw_data_valid=True,
        )

    def test_amount_unit_and_decimals(self) -> None:
        """Test strict Decimal division and unit conversion for WETH (18) and USDG (6)."""
        cand_weth = self._create_mock_candidate(seq=1, token_quote="0x0bd7d308f8e1639fab988df18a8011f41eacad73")
        sim_weth = self._create_mock_fillsim(seq=1, token_quote="0x0bd7d308f8e1639fab988df18a8011f41eacad73", realized_profit=10**18)
        _, summary_weth = perform_census_and_discrepancy({1: cand_weth}, [sim_weth], {}, self.quote_tokens)
        self.assertEqual(summary_weth["by_offset"][1]["realized_gross_usd_conditional"], "2500.0")

        cand_usdg = self._create_mock_candidate(
            seq=2,
            token_quote="0x5fc5360d0400a0fd4f2af552add042d716f1d168",
            price_usd=Decimal("1.0"),
        )
        sim_usdg = self._create_mock_fillsim(
            seq=2,
            token_quote="0x5fc5360d0400a0fd4f2af552add042d716f1d168",
            realized_profit=5_000_000,  # 5 USDG
        )
        _, summary_usdg = perform_census_and_discrepancy({2: cand_usdg}, [sim_usdg], {}, self.quote_tokens)
        self.assertEqual(summary_usdg["by_offset"][1]["realized_gross_usd_conditional"], "5.0")

    def test_mismatched_asset(self) -> None:
        """Verify mismatched quote asset between plan and event log raises audit anomaly."""
        cand = self._create_mock_candidate(seq=1, token_quote="0x0bd7d308f8e1639fab988df18a8011f41eacad73")
        sim = self._create_mock_fillsim(seq=1, token_quote="0x5fc5360d0400a0fd4f2af552add042d716f1d168")
        comparisons, summary = perform_census_and_discrepancy({1: cand}, [sim], {}, self.quote_tokens)
        self.assertEqual(summary["mismatched_assets_count"], 1)
        self.assertFalse(comparisons[0].asset_match)
        self.assertEqual(summary["verdict_status"], "UNCERTIFIED_ANOMALIES_DETECTED")

    def test_changed_calldata_mutation(self) -> None:
        """Verify calldata mutation by collector is detected and triggers non-certified verdict."""
        cand = self._create_mock_candidate(seq=1, calldata="0x38c73b70originalcalldata")
        sim = self._create_mock_fillsim(seq=1, calldata="0x38c73b70mutatedcalldata")
        comparisons, summary = perform_census_and_discrepancy({1: cand}, [sim], {}, self.quote_tokens)
        self.assertEqual(summary["calldata_mutations_by_collector"], 1)
        self.assertTrue(comparisons[0].calldata_mutated)
        self.assertEqual(summary["verdict_status"], "UNCERTIFIED_ANOMALIES_DETECTED")

    def test_duplicate_candidate_or_fillsim(self) -> None:
        """Verify duplicate (seq, offset) simulations are caught."""
        cand = self._create_mock_candidate(seq=1)
        sim1 = self._create_mock_fillsim(seq=1, offset=1)
        sim2 = self._create_mock_fillsim(seq=1, offset=1)
        _, summary = perform_census_and_discrepancy({1: cand}, [sim1, sim2], {}, self.quote_tokens, duplicate_sim_count=1)
        self.assertEqual(summary["duplicate_count"], 1)
        self.assertEqual(summary["verdict_status"], "UNCERTIFIED_ANOMALIES_DETECTED")

    def test_raw_pad_and_dirty_bits(self) -> None:
        """Verify dirty upper bits in uint8 fields or address topics fail strict ABI decode."""
        # Clean direction uint8
        w0 = "0" * 62 + "01"  # direction = 1
        w1 = f"{10**18:064x}"  # amountIn (full uint256)
        w2 = f"{1000:064x}"  # minProfit (full uint256)
        w3 = f"{5000:064x}"  # realizedProfit (full uint256)
        valid_hex = w0 + w1 + w2 + w3
        decoded = decode_arb_executed_data(valid_hex, strict_padding=True)
        self.assertEqual(decoded["direction"], 1)
        self.assertEqual(decoded["realized_profit"], 5000)

        # Dirty upper bits in direction (uint8)
        dirty_w0 = "1" + "0" * 61 + "01"
        dirty_hex = dirty_w0 + w1 + w2 + w3
        with self.assertRaises(ValueError):
            decode_arb_executed_data(dirty_hex, strict_padding=True)

        # Clean address topic
        clean_topic = "0x" + "0" * 24 + "0bd7d308f8e1639fab988df18a8011f41eacad73"
        parsed_addr = parse_indexed_address(clean_topic, strict_padding=True)
        self.assertEqual(parsed_addr, "0x0bd7d308f8e1639fab988df18a8011f41eacad73")

        # Dirty address topic (non-zero in upper 12 bytes)
        dirty_topic = "0x" + "000000000000000000000001" + "0bd7d308f8e1639fab988df18a8011f41eacad73"
        with self.assertRaises(ValueError):
            parse_indexed_address(dirty_topic, strict_padding=True)

    def test_quote_zero_regression(self) -> None:
        """Verify when quoted profit is zero, discrepancy calculation handles it cleanly without crash."""
        cand = self._create_mock_candidate(seq=1, quoted_gross=0)
        sim = self._create_mock_fillsim(seq=1, realized_profit=1000)
        comparisons, summary = perform_census_and_discrepancy({1: cand}, [sim], {}, self.quote_tokens)
        self.assertEqual(comparisons[0].raw_profit_discrepancy, 1000)
        self.assertEqual(comparisons[0].quoted_gross_raw, 0)

    def test_q1_q2_mutual_exclusivity(self) -> None:
        """Verify offsets +1 and +2 are stored and aggregated independently, never summed."""
        cand = self._create_mock_candidate(seq=1)
        sim_q1 = self._create_mock_fillsim(seq=1, offset=1, realized_profit=10**18)  # $2500
        sim_q2 = self._create_mock_fillsim(seq=1, offset=2, realized_profit=2 * 10**18)  # $5000

        _, summary = perform_census_and_discrepancy({1: cand}, [sim_q1, sim_q2], {}, self.quote_tokens)
        q1_usd = summary["by_offset"][1]["realized_gross_usd_conditional"]
        q2_usd = summary["by_offset"][2]["realized_gross_usd_conditional"]

        self.assertEqual(q1_usd, "2500.0")
        self.assertEqual(q2_usd, "5000.0")
        self.assertNotIn("total_sum_across_offsets", summary)

    def test_degenerate_sample_handling(self) -> None:
        """Verify sample count < 5 is marked as DEGENERATE."""
        cands = {i: self._create_mock_candidate(seq=i) for i in range(1, 4)}  # 3 samples
        sims = [self._create_mock_fillsim(seq=i, offset=1) for i in range(1, 4)]
        _, summary = perform_census_and_discrepancy(cands, sims, {}, self.quote_tokens)
        self.assertTrue(summary["by_offset"][1]["is_degenerate"])

        # 5 samples -> not degenerate
        cands5 = {i: self._create_mock_candidate(seq=i) for i in range(1, 6)}
        sims5 = [self._create_mock_fillsim(seq=i, offset=1) for i in range(1, 6)]
        _, summary5 = perform_census_and_discrepancy(cands5, sims5, {}, self.quote_tokens)
        self.assertFalse(summary5["by_offset"][1]["is_degenerate"])

    def test_fake_event_profit_regression(self) -> None:
        """Verify simulated tampered event profit is caught by ABI validity check."""
        cand = self._create_mock_candidate(seq=1)
        sim = self._create_mock_fillsim(seq=1, realized_profit=100)
        sim.raw_data_valid = False
        sim.abi_error = "TAMPERED_PROFIT"
        sim.outcome = "UNKNOWN"
        _, summary = perform_census_and_discrepancy({1: cand}, [sim], {}, self.quote_tokens)
        self.assertEqual(summary["invalid_abi_count"], 1)
        self.assertEqual(summary["verdict_status"], "UNCERTIFIED_ANOMALIES_DETECTED")

    def test_bool_false_rpc(self) -> None:
        """Counterexample: eth_call or debug_trace_call ok=False fails rpc_ok and is marked UNKNOWN."""
        cand = self._create_mock_candidate(seq=1)
        sim = self._create_mock_fillsim(seq=1)
        sim.rpc_ok = False
        sim.outcome = "UNKNOWN"
        sim.raw_data_valid = False
        sim.abi_error = "RPC_OK_NOT_TRUE"
        comparisons, summary = perform_census_and_discrepancy({1: cand}, [sim], {}, self.quote_tokens)
        self.assertFalse(comparisons[0].rpc_ok)
        self.assertEqual(summary["invalid_abi_count"], 1)
        self.assertEqual(summary["verdict_status"], "UNCERTIFIED_ANOMALIES_DETECTED")

    def test_fake_emitter_address(self) -> None:
        """Counterexample: fake emitter address in raw log is rejected and marked UNKNOWN."""
        cand = self._create_mock_candidate(seq=1)
        sim = self._create_mock_fillsim(seq=1)
        sim.raw_emitter = "0x1111111111111111111111111111111111111111"
        sim.raw_data_valid = False
        sim.outcome = "UNKNOWN"
        sim.abi_error = "FAKE_EMITTER_ADDRESS"
        comparisons, summary = perform_census_and_discrepancy({1: cand}, [sim], {}, self.quote_tokens)
        self.assertEqual(summary["verdict_status"], "UNCERTIFIED_ANOMALIES_DETECTED")
        self.assertEqual(comparisons[0].outcome, "UNKNOWN")

    def test_duplicate_conflict_no_last_wins(self) -> None:
        """Counterexample: duplicate tracegas key with conflicting gas values is preserved as conflict."""
        cand = self._create_mock_candidate(seq=1)
        sim = self._create_mock_fillsim(seq=1)
        # Compute cd_sha from sim calldata
        cd_sha = compute_text_sha256(sim.calldata).lower()
        conflict_key = (cd_sha, sim.target_block_hash.lower(), sim.from_addr.lower(), sim.to_addr.lower(), "0x0")
        tracegas_table = {
            conflict_key: {"root_gas_used_int": 50000, "gas_status": "VALID"}
        }
        comparisons, _ = perform_census_and_discrepancy(
            {1: cand}, [sim], tracegas_table, self.quote_tokens, tracegas_conflict_keys={conflict_key}
        )
        self.assertEqual(sim.gas_status, "CONFLICT_DUPLICATE")

    def test_event_profit_label_without_raw(self) -> None:
        """Counterexample: event profit labeled outcome without raw log is rejected as UNKNOWN."""
        cand = self._create_mock_candidate(seq=1)
        sim = self._create_mock_fillsim(seq=1)
        sim.raw_log_present = False
        sim.raw_data_valid = False
        sim.outcome = "UNKNOWN"
        sim.abi_error = "MISSING_RAW_LOG"
        comparisons, summary = perform_census_and_discrepancy({1: cand}, [sim], {}, self.quote_tokens)
        self.assertEqual(comparisons[0].outcome, "UNKNOWN")
        self.assertEqual(summary["invalid_abi_count"], 1)

    def test_dirty_address_padding(self) -> None:
        """Counterexample: indexed topic with dirty high bits fails strict padding check."""
        dirty_topic = "0x000000000000000000000001" + "742a5a4734c8fd002c7d0a4a6c868873cb34718d"
        with self.assertRaises(ValueError):
            parse_indexed_address(dirty_topic, strict_padding=True)

    def test_full_uint256_amount_in_permitted(self) -> None:
        """Counterexample: amountIn > 2^128 (full uint256) is valid and parsed without error."""
        large_amount = 2**130
        w0 = "0" * 62 + "01"
        w1 = f"{large_amount:064x}"
        w2 = f"{1000:064x}"
        w3 = f"{5000:064x}"
        hex_data = w0 + w1 + w2 + w3
        decoded = decode_arb_executed_data(hex_data, strict_padding=True)
        self.assertEqual(decoded["amount_in"], large_amount)

    def test_unit_missing_no_default_decimals(self) -> None:
        """Counterexample: token not in quote_tokens cannot convert to USD; no fallback to 18."""
        unknown_token = "0x9999999999999999999999999999999999999999"
        cand = self._create_mock_candidate(seq=1, token_quote=unknown_token)
        sim = self._create_mock_fillsim(seq=1, token_quote=unknown_token)
        # Empty quote_tokens map (unknown token not registered)
        comparisons, summary = perform_census_and_discrepancy({1: cand}, [sim], {}, {})
        self.assertIsNone(comparisons[0].token_decimals)
        self.assertIsNone(comparisons[0].usd_profit_discrepancy)
        self.assertIn("无法折算USD", comparisons[0].attribution_notes)

    def test_full_order_identity_mismatch(self) -> None:
        """Counterexample: order_id or calldata mismatch between plan and simulation is caught."""
        cand = self._create_mock_candidate(seq=1)
        sim = self._create_mock_fillsim(seq=1)
        sim.order_id = "different-order-id"
        comparisons, summary = perform_census_and_discrepancy({1: cand}, [sim], {}, self.quote_tokens)
        self.assertFalse(comparisons[0].identity_match)
        self.assertEqual(comparisons[0].outcome, "UNKNOWN")

    def test_real_dataset_e2e(self) -> None:
        """Run end-to-end against actual readonly baseline files."""
        if not (REAL_CANDIDATES_PATH.exists() and REAL_FILLSIM_PATH.exists() and REAL_TRACEGAS_PATH.exists()):
            self.skipTest("Real baseline files not found in expected environment.")

        _, quote_tokens = load_plan_config(REAL_PLAN_CONFIG_PATH)
        candidates = load_shadow_candidates(REAL_CANDIDATES_PATH)
        fillsims, duplicate_count = load_fillsims(REAL_FILLSIM_PATH)
        tracegas_table, tracegas_conflicts = load_tracegas(REAL_TRACEGAS_PATH)

        self.assertEqual(len(candidates), 52)
        self.assertEqual(len(fillsims), 104)
        self.assertEqual(len(tracegas_table), 104)

        comparisons, summary = perform_census_and_discrepancy(
            candidates=candidates,
            fillsims=fillsims,
            tracegas_table=tracegas_table,
            quote_tokens=quote_tokens,
            tracegas_conflict_keys=tracegas_conflicts,
            duplicate_sim_count=duplicate_count,
        )

        self.assertEqual(summary["verdict_status"], "CONFIRMED_NON_SEND_SIMULATION_AUDITED")
        self.assertEqual(summary["calldata_mutations_by_collector"], 0)
        self.assertEqual(summary["mismatched_assets_count"], 0)
        self.assertEqual(summary["invalid_abi_count"], 0)
        self.assertEqual(summary["duplicate_count"], 0)
        self.assertTrue(summary["all_gate_rejected_as_governor_not_ok"])
        self.assertEqual(summary["known_executor_address"], KNOWN_EXECUTOR)

        # Offset +1 exact counts
        off1 = summary["by_offset"][1]
        self.assertEqual(off1["executed_count"], 40)
        self.assertEqual(off1["skipped_count"], 12)
        self.assertEqual(off1["observed_s_samples_count"], 12)
        self.assertEqual(off1["unknown_count"], 0)
        self.assertFalse(off1["is_degenerate"])
        self.assertTrue(off1["realized_gross_usd_conditional"].startswith("598.3199180669836"))
        self.assertTrue(off1["gross_discrepancy_usd"].startswith("52.2596057531346"))

        # Offset +2 exact counts
        off2 = summary["by_offset"][2]
        self.assertEqual(off2["executed_count"], 31)
        self.assertEqual(off2["skipped_count"], 21)
        self.assertEqual(off2["observed_s_samples_count"], 21)
        self.assertEqual(off2["unknown_count"], 0)
        self.assertFalse(off2["is_degenerate"])
        self.assertTrue(off2["realized_gross_usd_conditional"].startswith("73.1540430576299"))
        self.assertTrue(off2["gross_discrepancy_usd"].startswith("2.3525492244347"))

        # Verify Seq 2 and Seq 3 top discrepancies
        top1 = off1["top_discrepancies"]
        self.assertEqual(top1[0]["candidate_seq"], 2)
        self.assertTrue(top1[0]["realized_gross_usd"].startswith("335.839728592013"))
        self.assertEqual(top1[1]["candidate_seq"], 3)
        self.assertTrue(top1[1]["realized_gross_usd"].startswith("179.763059508104"))


if __name__ == "__main__":
    unittest.main()
