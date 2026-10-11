"""Tests against the bounded, frozen AU/AV source fixtures (no synthetic positives)."""
from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.onchain_research import cycle_closure as m
from tools.onchain_research import gen_g024ba_real_fixture as g


@unittest.skipUnless(all(p.is_file() for p in g.INDEXES), "frozen AU/AV indexes unavailable")
class FrozenRealFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source_sha = g.sha(ROOT / "tools/onchain_research/cycle_closure.py")
        cls.inputs, cls.pairs, cls.skipped = g.scan()
        cls.results = {}
        for item in cls.pairs:
            row = item["row"]
            tx, receipt = row["tx"], row["receipt"]
            result = m.analyze(tx, receipt, chain=str(row.get("namespace", "unknown")))
            flows = g.independent_flows(tx, receipt) if m.hxint(receipt.get("status")) == 1 else {}
            cls.results[row["sample_id"]] = (result, flows, g._m_matches_independent(result, flows))

    def test_runtime_transfer_keccak_matches_m(self):
        self.assertEqual(g.transfer_topic(), m.TRANSFER)

    def test_frozen_pairs_deep_bind_to_original_rpc_results(self):
        self.assertEqual(len(self.pairs), 17)
        self.assertEqual(self.skipped, [])
        for item in self.pairs:
            self.assertEqual(item["bindings"]["tx"]["body_sha256"],
                             g.sha(Path(item["bindings"]["tx"]["body_path"])))
            self.assertEqual(item["bindings"]["receipt"]["body_sha256"],
                             g.sha(Path(item["bindings"]["receipt"]["body_path"])))

    def test_mutated_copied_receipt_log_rejected_even_with_fresh_pair_sha(self):
        item = self.pairs[0]
        changed = copy.deepcopy(item["row"])
        changed["receipt"]["logs"][0]["data"] = "0x" + "0" * 64
        # Recomputing a self-hash does not restore equality to the original body pointer.
        self.assertNotEqual(g.pair_sha(changed["tx"], changed["receipt"]),
                            g.pair_sha(item["row"]["tx"], item["row"]["receipt"]))
        with self.assertRaises(ValueError):
            g.verify_pair(item["index"], changed)

    def test_independent_actor_integer_totals_match_m_gross_ledgers(self):
        checked = 0
        for sample, (result, flows, matched) in self.results.items():
            if m.hxint(result.get("status")) != 1:
                continue
            self.assertTrue(matched, sample)
            for tokens in flows.values():
                for f in tokens.values():
                    self.assertEqual(f["delta"], f["in"] - f["out"])
                    self.assertGreaterEqual(f["out"], 0)
                    self.assertGreaterEqual(f["in"], 0)
                    checked += 1
        self.assertGreater(checked, 0)

    def test_real_failed_and_single_swap_counterexamples(self):
        failures = [x for x in self.pairs if x["row"].get("classification") == "failed"]
        singles = [x for x in self.pairs if x["row"].get("classification") == "singleSwap"]
        self.assertTrue(failures)
        self.assertTrue(singles)
        failed_result, failed_flows, failed_match = self.results[failures[0]["row"]["sample_id"]]
        self.assertEqual(m.hxint(failed_result["status"]), 0)
        self.assertEqual(failed_result["observed_token_cycle"], False)
        self.assertEqual(failed_flows, {})
        self.assertTrue(failed_match)
        one_result, _, _ = self.results[singles[0]["row"]["sample_id"]]
        self.assertEqual(m.hxint(one_result["status"]), 1)
        self.assertEqual(one_result["swap_event_count"], 1)
        self.assertIsNot(one_result["observed_token_cycle"], True)

    def test_no_real_positive_is_explicitly_not_tested(self):
        positives = [sid for sid, (r, f, matched) in self.results.items()
                     if matched and g._positive(r, f)]
        if positives:
            self.assertTrue(all(self.results[sid][0]["observed_token_cycle"] is True for sid in positives))
        else:
            self.assertEqual(positives, [])
            self.assertTrue(all(r[0]["observed_token_cycle"] is not True
                                for r in self.results.values()))

    def test_m_source_sha_unchanged_during_fixture_replay(self):
        self.assertEqual(self.source_sha, g.sha(ROOT / "tools/onchain_research/cycle_closure.py"))


if __name__ == "__main__":
    unittest.main()
