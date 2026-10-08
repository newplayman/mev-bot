import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from audit_exact80 import audit
from evaluate import evaluate, expand_records
from trigger import FeedCandidate, TriggerGate

EXACT80 = HERE.parents[2] / "mev-bot-artifacts/ops/t2/feed/T005-supplement/exact80.json"
ALL_GATES = {"parent_anchor": True, "prefix_complete": True, "environment_complete": True,
             "chain_id_matches": True, "l1_context_complete": True,
             "arbos_semantics_supported": True}


def qualified_source(source="forward_same_host"):
    return {"prediction_source": "FEED_REVM_SEQUENTIAL",
            "qualification": {"qualified": True, "reasons": [], "actual_source": source,
                               "gates": dict(ALL_GATES)}}


def complete_timing():
    return {"feed_recv_mono_ns": 100, "decode_started_mono_ns": 105,
            "decode_done_mono_ns": 110, "maintenance_done_mono_ns": 115,
            "queue_enter_mono_ns": 120, "simulation_started_mono_ns": 125,
            "prediction_done_mono_ns": 130, "actual_log_mono_ns": 150,
            "clock_domain_id": "node-A", "actual_log_clock_domain_id": "node-A",
            "pipeline_components_complete": True}


class EvaluationTests(unittest.TestCase):
    def test_missing_feed_and_unrun_simulation_are_null_not_zero(self):
        result = evaluate([{"tx_hash": "0x1", "pool_type": "V3",
                            "pool_id": "0xpool",
                            "simulation_status": "not_run", "predicted_state": None,
                            "actual_state": None, **qualified_source()}], minimum_n=30)
        row = result["rows"][0]
        self.assertIsNone(row["state_match"])
        self.assertIsNone(row["net_lead_ms"])
        self.assertEqual(result["by_pool_type"]["V3"]["simulation_failed_or_not_run_eligible"], 1)
        self.assertEqual(result["by_pool_type"]["V3"]["qualification"], "DEGENERATE")

    def test_v4_requires_all_state_fields(self):
        result = evaluate([{"pool_type": "V4", "simulation_status": "simulated",
                            "tx_hash": "0x01", "pool_id": "0xpool",
                            "predicted_state": {"sqrtPriceX96": "10", "tick": 1},
                            "actual_state": {"sqrtPriceX96": 10, "tick": 1, "liquidity": 5},
                            **qualified_source()}], minimum_n=30)
        self.assertIsNone(result["rows"][0]["state_match"])
        self.assertEqual(result["rows"][0]["missing_state_fields"], ["liquidity"])
        self.assertEqual(result["by_pool_type"]["V4"]["conditional_compared_denominator"], 0)

    def test_partial_state_mismatch_is_not_in_denominator(self):
        result = evaluate([{"pool_type": "V4", "simulation_status": "simulated",
                            "tx_hash": "0x02", "pool_id": "0xpool",
                            "predicted_state": {"sqrtPriceX96": 10, "tick": 1},
                            "actual_state": {"sqrtPriceX96": 11, "tick": 1, "liquidity": 7},
                            **qualified_source()}], minimum_n=1)
        self.assertIsNone(result["rows"][0]["state_match"])
        self.assertEqual(result["by_pool_type"]["V4"]["conditional_compared_denominator"], 0)

    def test_operational_threshold_and_degenerate_n(self):
        rows = [{"pool_type": "V2", "simulation_status": "simulated",
                 "tx_hash": f"0x{i:064x}", "pool_id": "0xpool",
                 "predicted_state": {"reserve0": i, "reserve1": i + 1},
                 "actual_state": {"reserve0": i, "reserve1": i + 1}, **qualified_source()}
                for i in range(29)]
        self.assertEqual(evaluate(rows, 30)["by_pool_type"]["V2"]["qualification"], "DEGENERATE")
        rows.append({"pool_type": "V2", "simulation_status": "simulated",
                     "tx_hash": "0x1e", "pool_id": "0xpool",
                     "predicted_state": {"reserve0": 30, "reserve1": 31},
                     "actual_state": {"reserve0": 30, "reserve1": 31}, **qualified_source()})
        self.assertEqual(evaluate(rows, 30)["by_pool_type"]["V2"]["qualification"], "QUALIFIED")

    def test_99_percent_accuracy_is_computed_at_n100(self):
        rows = [{"pool_type": "V2", "simulation_status": "simulated",
                 "tx_hash": f"0x{i:064x}", "pool_id": "0xpool",
                 "predicted_state": {"reserve0": i, "reserve1": i + 1},
                 "actual_state": {"reserve0": i, "reserve1": i + 1}, **qualified_source()}
                for i in range(100)]
        rows[-1]["actual_state"]["reserve0"] = -1
        result = evaluate(rows, 30)["by_pool_type"]["V2"]
        self.assertEqual(result["operational_accuracy"], .99)
        self.assertEqual(result["qualification"], "QUALIFIED")

    def test_failed_attempt_stays_in_operational_denominator(self):
        rows = [{"pool_type": "V2", "simulation_status": "simulated",
                 "tx_hash": f"0x{i:064x}", "pool_id": "0xpool",
                 "predicted_state": {"reserve0": i, "reserve1": i + 1},
                 "actual_state": {"reserve0": i, "reserve1": i + 1}, **qualified_source()}
                for i in range(30)]
        rows.append({"pool_type": "V2", "simulation_status": "failed",
                     "tx_hash": "0xdead", "pool_id": "0xpool",
                     "predicted_state": None, "actual_state": None, **qualified_source()})
        summary = evaluate(rows, 30)["by_pool_type"]["V2"]
        self.assertEqual(summary["causally_eligible_attempt_denominator"], 31)
        self.assertEqual(summary["operational_trigger_denominator"], 31)
        self.assertEqual(summary["conditional_compared_denominator"], 30)
        self.assertAlmostEqual(summary["operational_accuracy"], 30 / 31)
        self.assertEqual(summary["qualification"], "BELOW_THRESHOLD")

    def test_unsupported_arbos_matches_are_diagnostic_only(self):
        q = qualified_source()
        q["qualification"]["gates"]["arbos_semantics_supported"] = False
        rows = [{"pool_type": "V4", "simulation_status": "simulated",
                 "tx_hash": f"0x{i:064x}", "pool_id": "0xpool",
                 "predicted_state": {"sqrtPriceX96": 5, "tick": 1, "liquidity": 2},
                 "actual_state": {"sqrtPriceX96": 5, "tick": 1, "liquidity": 2}, **q}
                for i in range(32)]
        summary = evaluate(rows, 30)["by_pool_type"]["V4"]
        self.assertEqual(summary["causally_eligible_attempt_denominator"], 0)
        self.assertEqual(summary["diagnostic_matches_excluded"], 32)
        self.assertEqual(summary["operational_trigger_denominator"], 32)
        self.assertEqual(summary["trigger_coverage"], 0.0)
        self.assertIsNone(summary["operational_accuracy"])
        self.assertEqual(summary["qualification"], "DEGENERATE")

    def test_cache_miss_gate_failure_stays_in_operational_denominator(self):
        rows = [{"tx_hash": f"0x{i:064x}", "pool_id": "0xpool", "pool_type": "V2",
                 "simulation_status": "simulated", "prediction_source": "FEED_REVM_SEQUENTIAL",
                 "predicted_state": {"reserve0": i, "reserve1": i + 1},
                 "actual_state": {"reserve0": i, "reserve1": i + 1}, **qualified_source()}
                for i in range(30)]
        miss = {"tx_hash": "0xcachemiss", "pool_id": "0xpool", "pool_type": "V2",
                "simulation_status": "failed", "prediction_source": "FEED_REVM_SEQUENTIAL",
                "predicted_state": None, "actual_state": None, **qualified_source()}
        miss["qualification"]["gates"]["parent_anchor"] = False
        rows.append(miss)
        summary = evaluate(rows, 30)["by_pool_type"]["V2"]
        self.assertEqual(summary["conditional_compared_denominator"], 30)
        self.assertEqual(summary["operational_trigger_denominator"], 31)
        self.assertAlmostEqual(summary["trigger_coverage"], 30 / 31)
        self.assertAlmostEqual(summary["operational_accuracy"], 30 / 31)
        self.assertEqual(summary["qualification"], "BELOW_THRESHOLD")

    def test_net_lead_requires_eligible_forward_same_host_complete_pipeline(self):
        row = {"pool_type": "V2", "simulation_status": "simulated",
               "tx_hash": "0xlead", "pool_id": "0xpool",
               "predicted_state": {"reserve0": 1, "reserve1": 2},
               "actual_state": {"reserve0": 1, "reserve1": 2},
               **complete_timing(), **qualified_source()}
        result = evaluate([row], 1)["rows"][0]
        self.assertAlmostEqual(result["feed_to_prediction_ms"], 30 / 1e6)
        self.assertAlmostEqual(result["net_lead_ms"], 20 / 1e6)
        row["qualification"]["actual_source"] = "replay_causal"
        self.assertIsNone(evaluate([row], 1)["rows"][0]["net_lead_ms"])
        row["qualification"]["actual_source"] = "diagnostic_fixture"
        self.assertIsNone(evaluate([row], 1)["rows"][0]["net_lead_ms"])

    def test_declared_qualified_true_does_not_override_failed_gate(self):
        q = qualified_source()
        q["qualification"]["gates"]["parent_anchor"] = False
        row = {"pool_type": "V3", "simulation_status": "simulated",
               "tx_hash": "0xclaim", "pool_id": "0xpool",
               "predicted_state": {"sqrtPriceX96": 1, "tick": 0, "liquidity": 2},
               "actual_state": {"sqrtPriceX96": 1, "tick": 0, "liquidity": 2}, **q}
        result = evaluate([row], 1)["rows"][0]
        self.assertTrue(result["claimed_qualified"])
        self.assertFalse(result["causal_gates_pass"])
        self.assertTrue(result["claim_conflicts_with_gates"])
        self.assertEqual(result["failed_causal_gates"], ["parent_anchor"])

    def test_repeated_event_key_counts_once(self):
        row = {"block_hash": "0xblock", "tx_hash": "0xtx", "pool_id": "0xpool",
               "pool_type": "V2", "simulation_status": "simulated",
               "predicted_state": {"reserve0": 1, "reserve1": 2},
               "actual_state": {"reserve0": 1, "reserve1": 2}, **qualified_source()}
        result = evaluate([dict(row) for _ in range(30)], 30)
        self.assertEqual(result["by_pool_type"]["V2"]["causally_eligible_attempt_denominator"], 1)
        self.assertEqual(result["by_pool_type"]["V2"]["qualification"], "DEGENERATE")
        self.assertEqual(result["deduplication"]["exact_duplicates_removed"], 29)

    def test_conflicting_duplicate_is_unknown_and_missing_identity_ineligible(self):
        common = {"tx_hash": "0xtx", "pool_id": "0xpool", "pool_type": "V2",
                  "simulation_status": "simulated", "actual_state": {"reserve0": 1, "reserve1": 2},
                  **qualified_source()}
        one = {**common, "predicted_state": {"reserve0": 1, "reserve1": 2}}
        two = {**common, "predicted_state": {"reserve0": 9, "reserve1": 2}}
        no_id = {**common, "tx_hash": None, "predicted_state": {"reserve0": 1, "reserve1": 2}}
        result = evaluate([one, two, no_id], 1)
        self.assertEqual(result["deduplication"]["conflicting_event_keys"], 1)
        self.assertEqual(result["by_pool_type"]["V2"]["causally_eligible_attempt_denominator"], 0)
        self.assertEqual(result["by_pool_type"]["V2"]["identity_conflicts"], 1)
        self.assertEqual(result["by_pool_type"]["V2"]["identity_missing"], 1)

    def test_block_tx_pool_rows_flatten_with_inherited_qualification(self):
        block = {"block_number": 7, "qualification": {"qualified": False,
                 "actual_source": "NONE", "gates": dict(ALL_GATES)},
                 "tx_results": [{"tx_hash": "0xtx", "pool_rows": [
                     {"pool_id": "0xp", "pool_type": "V2", "actual_state": None,
                      "predicted_state": {"reserve0": 1, "reserve1": 2},
                      "simulation_status": "simulated"}]}]}
        [row] = list(expand_records([block]))
        self.assertEqual(row["block_number"], 7)
        self.assertEqual(row["tx_hash"], "0xtx")
        self.assertEqual(row["pool_id"], "0xp")
        res = evaluate([row], 1)["rows"][0]
        self.assertFalse(res["causal_eligible"])
        self.assertIsNone(res["net_lead_ms"])

    def test_block_aggregate_pool_row_without_tx_hash_is_not_per_tx_eligible(self):
        block = {"block_hash": "0xb", "qualification": {"gates": dict(ALL_GATES)},
                 "actual_source": "forward_same_host",
                 "tx_results": [{"tx_hash": "0xtx", "status": "success"}],
                 "pool_rows": [{"pool_id": "0xp", "pool_type": "V3",
                                "simulation_status": "simulated",
                                "predicted_state": {"sqrtPriceX96": 1, "tick": 0, "liquidity": 2},
                                "actual_state": {"sqrtPriceX96": 1, "tick": 0, "liquidity": 2},
                                "pool_event_ordinal": 1}]}
        [row] = list(expand_records([block]))
        out = evaluate([row], 1)
        self.assertEqual(out["by_pool_type"]["V3"]["identity_missing"], 1)
        self.assertEqual(out["by_pool_type"]["V3"]["causally_eligible_attempt_denominator"], 0)


class TriggerTests(unittest.TestCase):
    def test_unknown_child_hash_emits_provisional_shadow_intent(self):
        gate = TriggerGate(epoch=4, canonical_parent_hash="0xparent")
        c = FeedCandidate(4, 9, None, "0xparent", "0xtx", 2,
                          feed_sequence=900, payload_digest="0xpayloaddigest")
        intent = gate.offer(c)
        self.assertEqual(intent["evaluation_entry"], "block_final_shared_evaluator")
        self.assertTrue(intent["provisional"])
        self.assertIsNone(intent["block_hash"])
        self.assertEqual(intent["send_path"], "not_invoked")
        self.assertIsNotNone(intent["provisional_id"])
        self.assertIsNone(gate.offer(c))

    def test_wrong_parent_hash_rejects_candidate(self):
        gate = TriggerGate(epoch=1, canonical_parent_hash="0xparent")
        c = FeedCandidate(1, 10, None, "0xwrong", "0xtx", 0,
                          feed_sequence=100, payload_digest="0xdigest")
        self.assertIsNone(gate.offer(c))

    def test_canonical_payload_conflict_revokes_provisional(self):
        gate = TriggerGate(epoch=2, canonical_parent_hash="0xparent")
        c = FeedCandidate(2, 20, None, "0xparent", "0xtx", 0,
                          feed_sequence=200, payload_digest="0xdigest-a")
        gate.offer(c)
        self.assertFalse(gate.on_block_final(2, "0xcanonical", 200,
                                             parent_hash="0xparent",
                                             payload_digest="0xdigest-b"))
        self.assertEqual(gate.revoked[-1]["status"], "revoked:canonical_payload_digest_missing_or_conflict")
        self.assertEqual(gate.confirmed, [])
        # A finalization closes only sequence 200; feed sequence 201 remains live.
        next_candidate = FeedCandidate(2, 21, None, "0xcanonical", "0xtx2", 0,
                                       feed_sequence=201, payload_digest="0xdigest-c")
        self.assertIsNotNone(gate.offer(next_candidate))

    def test_canonical_parent_conflict_revokes_provisional(self):
        gate = TriggerGate(epoch=2, canonical_parent_hash="0xparent")
        c = FeedCandidate(2, 20, None, "0xparent", "0xtx", 0,
                          feed_sequence=200, payload_digest="0xdigest")
        gate.offer(c)
        self.assertFalse(gate.on_block_final(2, "0xcanonical", 200,
                                             parent_hash="0xother",
                                             payload_digest="0xdigest"))
        self.assertEqual(gate.revoked[-1]["status"], "revoked:canonical_parent_hash_conflict")

    def test_unknown_child_hash_is_canonically_corrected_after_block_final(self):
        gate = TriggerGate(epoch=3, canonical_parent_hash="0xparent")
        c = FeedCandidate(3, 30, None, "0xparent", "0xtx", 1,
                          feed_sequence=300, payload_digest="0xdigest")
        gate.offer(c)
        self.assertTrue(gate.on_block_final(3, "0xcanonical", 300,
                                            parent_hash="0xparent",
                                            payload_digest="0xdigest"))
        self.assertEqual(gate.confirmed[-1]["canonical_child_hash"], "0xcanonical")
        self.assertEqual(gate.canonical_parent_hash, "0xcanonical")

    def test_known_child_legacy_finalization_does_not_close_future_feed(self):
        gate = TriggerGate(epoch=5, canonical_parent_hash="0xparent")
        c = FeedCandidate(5, 9, "0xblock", "0xparent", "0xtx", 2)
        self.assertIsNotNone(gate.offer(c))
        self.assertTrue(gate.on_block_final(5, "0xblock"))
        self.assertTrue(gate.active)
        next_candidate = FeedCandidate(5, 10, "0xb2", "0xblock", "0xt2", 1)
        self.assertIsNotNone(gate.offer(next_candidate))

    def test_reorg_revokes_old_provisionals_and_blocks_old_epoch(self):
        gate = TriggerGate(epoch=6, canonical_parent_hash="0xparent")
        c = FeedCandidate(6, 60, None, "0xparent", "0xtx", 0,
                          feed_sequence=600, payload_digest="0xdigest")
        gate.offer(c)
        gate.on_reorg(7, "0xnewparent", ["0xorphan"])
        self.assertEqual(gate.revoked[0]["status"], "revoked_by_reorg")
        self.assertIsNone(gate.offer(c))
        self.assertFalse(gate.on_block_final(6, "0xorphan"))


class SourceAuditTests(unittest.TestCase):
    def test_real_t005_exact80_is_partial_diagnostic(self):
        if not EXACT80.exists():
            self.skipTest("external sibling artifact is not mounted")
        result = audit(EXACT80)
        self.assertEqual(result["exact_rows"], 80)
        self.assertEqual(result["idx0_rows"], 80)
        self.assertEqual(result["sender_account_missing"], 0)
        self.assertEqual(result["entry_account_missing"], 65)
        self.assertEqual(result["entry_account_present"], 15)
        self.assertEqual(result["entry_account_field_counts"]["storage"], 2)
        self.assertEqual(result["sender_account_field_counts"]["code"], 5)
        self.assertEqual(result["reported_prediction_prefix_complete_rows"], 55)
        self.assertEqual(result["known_readset_rows"], 0)
        self.assertEqual(result["arbos_0x6a_pool_effect"], "UNKNOWN")
        self.assertEqual(result["classification"], "partial_diagnostic_only")
        self.assertEqual(result["rows"][0]["decoded_feed_block"]["status"], "OK")
        self.assertEqual(result["rows"][0]["decoded_feed_block"]["target_signed_ordinal"], 0)
        self.assertGreater(len(result["rows"][0]["feed_frame"]["message"]["message"]["l2Msg"]), 0)


if __name__ == "__main__":
    unittest.main()
