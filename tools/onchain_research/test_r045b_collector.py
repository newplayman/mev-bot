#!/usr/bin/env python3
"""Behavior tests exercise the production RPC transport, parser, and verdict gates."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tools.onchain_research import r045b_collector as c


class FakeResponse:
    def __init__(self, body: bytes, status: int = 200): self.body, self.status = body, status
    def read(self): return self.body


class R045bEvidenceTests(unittest.TestCase):
    def setUp(self):
        fixture_root = c.OUT_DIR / "test-fixtures"
        fixture_root.mkdir(parents=True, exist_ok=True)
        self.tmp = Path(tempfile.mkdtemp(dir=fixture_root))
        self.state, self.raw = self.tmp / "state.json", self.tmp / "rpc.jsonl"

    # Fixtures remain under the external task output tree; no input or artifact is deleted.

    def client(self, opener, baseline=21):
        return c.ControlledRPCClient(state_path=self.state, raw_log_path=self.raw,
                                     custom_opener=opener, min_interval_s=0, initial_baseline_calls=baseline)

    def test_chain_id_required_before_other_rpc_methods(self):
        calls = []
        client = self.client(lambda req: (calls.append(req), FakeResponse(b'{"result":"0x1237"}'))[1])
        with self.assertRaisesRegex(RuntimeError, "eth_chainId"):
            client.call("eth_getLogs", [])
        self.assertEqual(calls, [])

    def test_http_429_latches_before_followup_opener_call(self):
        calls = []
        def opener(req):
            calls.append(req)
            return FakeResponse(b"too many requests", 429)
        client = self.client(opener)
        with self.assertRaisesRegex(RuntimeError, "latched"):
            client.call("eth_chainId", [])
        client.custom_opener = lambda req: (calls.append(req), FakeResponse(b'{"result":"0x1237"}'))[1]
        with self.assertRaisesRegex(RuntimeError, "latch"):
            client.call("eth_chainId", [])
        self.assertEqual(len(calls), 1)
        self.assertTrue(json.loads(self.state.read_text())["rate_limited_latched"])

    def test_json_quota_error_latches_even_when_caught(self):
        calls = []
        def opener(req):
            calls.append(req)
            return FakeResponse(b'{"error":{"code":-32000,"message":"quota exceeded"}}')
        client = self.client(opener)
        with self.assertRaisesRegex(RuntimeError, "latched"):
            client.call("eth_chainId", [])
        with self.assertRaises(RuntimeError): client.call("eth_chainId", [])
        self.assertEqual(len(calls), 1)

    def test_budget_increment_persists_across_restart_before_dispatch(self):
        client = self.client(lambda req: FakeResponse(b'{"result":"0x1237"}'))
        self.assertEqual(client.persisted_count, 21)
        client.call("eth_chainId", [])
        self.assertEqual(json.loads(self.state.read_text())["persisted_count"], 22)
        reserved_slot = json.loads(self.state.read_text())["next_allowed_epoch"]
        restarted = self.client(lambda req: FakeResponse(b'{"result":"0x1237"}'))
        self.assertEqual(restarted.persisted_count, 22)
        self.assertGreaterEqual(restarted.next_allowed_epoch, reserved_slot)
        with self.assertRaisesRegex(RuntimeError, "chainId"):
            restarted.call("eth_blockNumber", [])
        self.assertEqual(restarted.persisted_count, 22)

    def test_rpc_error_is_not_deployment_evidence(self):
        client = self.client(lambda req: FakeResponse(b'{"result":"0x1237"}'))
        client.call("eth_chainId", [])
        client.custom_opener = lambda req: FakeResponse(b'{"error":{"code":-32601,"message":"unknown selector"}}')
        with self.assertRaisesRegex(RuntimeError, "RPC error"):
            client.call("eth_call", [{"to":"0x0000000000000000000000000000000000000001","data":"0x12345678"}, "latest"])
        status, _ = c.verify_deployment_tier("candidate", False, False, True)
        self.assertEqual(status, "UNKNOWN")

    def test_actual_interval_ledger_intersection_only(self):
        result = c.interval_coverage((100, 200), [(10, 30), (130, 160), (150, 180)])
        self.assertEqual(result["covered_blocks"], 50)
        self.assertEqual(result["coverage_pct"], 50.0)
        empty = c.interval_coverage((100, 200), [])
        self.assertEqual(empty["coverage_pct"], 0.0)
        self.assertEqual(empty["status"], "UNCOVERED_OR_UNKNOWN")

    def test_missing_debt_source_is_unknown_and_frozen_field_is_parsed(self):
        val, _ = c.evaluate_active_debt(None, None, None, None, None)
        self.assertEqual(val, "UNKNOWN")
        p = self.tmp / "raw.json"; p.write_text('{"result":{"debt":123.5}}')
        val, reason = c.evaluate_active_debt(p, "result.debt", "0xabc", c.sha256_file(p), "USD")
        self.assertEqual(val, 123.5)
        self.assertIn("0xabc", reason)
        val, _ = c.evaluate_active_debt(p, "result.debt", "0xabc", "0"*64, "USD")
        self.assertEqual(val, "UNKNOWN")

    def test_degenerate_denominator_and_small_n_excluded(self):
        self.assertTrue(c.check_degeneracy(20, 0)[0])
        self.assertTrue(c.check_degeneracy(1, 3)[0])
        self.assertFalse(c.check_degeneracy(2, 3)[0])

    def test_verdict_missing_economics_never_abandons(self):
        for cov, net, cost in [(100, None, 0), (100, 3, None), (None, 0, 0)]:
            verdict, _ = c.assemble_g015_verdict(cov, net, cost)
            self.assertIn("STANDBY_LOW_COST", verdict)
            self.assertNotIn("ABANDON", verdict)
        self.assertIn("PUSH", c.assemble_g015_verdict(100, 4, 2)[0])
        self.assertIn("ABANDON", c.assemble_g015_verdict(100, 1, 2)[0])
        self.assertIn("STANDBY_LOW_COST", c.assemble_g015_verdict(50, 4, 2)[0])

    def test_official_source_must_contain_chain_and_exact_address(self):
        status, _ = c.verify_deployment_tier("fake", False, False, False)
        self.assertEqual(status, "UNKNOWN")
        self.assertFalse(c.official_source_address_chain_match("Mainnet address 0xAbC", "0xAbC"))
        self.assertFalse(c.official_source_address_chain_match("chain 4663; address differs", "0xAbC"))
        self.assertTrue(c.official_source_address_chain_match("RH 4663 address 0xAbC", "0xAbC"))
        candidates = c.parse_official_candidates()
        self.assertEqual(len(candidates), 4)
        self.assertTrue(all(x["official_address_evidence"] == "VERIFIED_IN_OFFICIAL_SOURCE" for x in candidates))
        self.assertTrue(all(x["deployed_status"] == "UNKNOWN_ONCHAIN_STATE_NOT_CHECKED" for x in candidates))
        self.assertTrue(all(len(x["source_sha256"]) == 64 for x in candidates))

    def test_production_collector_summary_stays_unknown_and_manifest_matches(self):
        summary = c.run_collection_and_analysis()
        self.assertEqual(summary["chain_id"], 4663)
        self.assertEqual(summary["coverage_ledger"]["coverage_pct"], 0.0)
        self.assertEqual(summary["non_morpho_metrics"]["real_samples_count"], 0)
        self.assertEqual(summary["non_morpho_metrics"]["active_debt"], "UNKNOWN")
        self.assertEqual(summary["window_utc"]["observed_head"], "UNKNOWN")
        self.assertIn("STANDBY_LOW_COST", summary["verdict"])
        manifest = json.loads((c.OUT_DIR / "manifest.json").read_text())
        for item in manifest["outputs"]:
            self.assertEqual(c.sha256_file(Path(item["path"])), item["sha256"])


if __name__ == "__main__": unittest.main(verbosity=2)
