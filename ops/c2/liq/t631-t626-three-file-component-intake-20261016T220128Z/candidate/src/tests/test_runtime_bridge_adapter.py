from __future__ import annotations
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import arb_runtime_adapter as runtime
from frozen_bridge_binding import bind_posthoc_record, bind_sender_record_tightened

CANDIDATE = Path(__file__).resolve().parents[2]
FIXTURES = CANDIDATE / "fixtures" / "bridge"

def items():
    outputs = json.loads((FIXTURES / "bridge_verified_output.json").read_text())
    journals = [json.loads(line) for line in (FIXTURES / "nodestate-would-send-journal.jsonl").read_text().splitlines() if line]
    events = [json.loads(line) for line in (FIXTURES / "nodestate-events-would-send-selected.jsonl").read_text().splitlines() if line]
    by_id = {row["event_id"]: row for row in journals}
    by_block = {row["event"]["block"]: row for row in events}
    return [{"bridge_output": output, "journal_record": by_id[output["event_id"]],
             "event_record": by_block[output["block"]]} for output in outputs]

def error_code(exc):
    return getattr(exc, "code", str(exc))

class RuntimeBridgeAdmissionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.items = items()
        cls.proof = bind_posthoc_record(cls.items[0])

    def test_runtime_intent_loader_requires_and_checks_bridge_before_use(self):
        doc = {
            "chain_id": runtime.CHAIN_ID,
            "to": self.proof["target"],
            "owner": self.proof["owner"],
            "value_wei": 0,
            "calldata": self.proof["calldata"],
            "prepared_block": self.proof["block"],
            "bridge_binding": self.items[0],
        }
        payload = json.dumps(doc).encode()
        with mock.patch.object(runtime, "read_regular", return_value=(Path("in-memory"), payload)):
            with self.assertRaises(runtime.GateFailure) as caught:
                runtime.RuntimeIntent.load("in-memory")
        self.assertEqual(error_code(caught.exception), "BRIDGE_DEADLINE_EXPIRED")

    def test_direct_runtime_intent_rejects_untransformed_legacy_bytes(self):
        deadline = self.proof["deadline"]
        tightened = bind_sender_record_tightened(self.items[0], observed_head=self.proof["block"],
            now_epoch=deadline - 1, provided_original_calldata=self.proof["calldata"])
        self.assertEqual(tightened["transformed_max_block"], self.proof["block"] + 1)
        self.assertEqual(tightened["max_block"], self.proof["block"] + 8)
        intent = runtime.RuntimeIntent(chain_id=runtime.CHAIN_ID, to=self.proof["target"], owner=self.proof["owner"],
            value_wei=0, calldata=self.proof["calldata"], prepared_block=self.proof["block"],
            prepared_block_hash="0x" + "00" * 32, prepared_unix_ns=1, prepared_max_fee_per_gas_wei=1, measured_gas=1,
            gas_evidence_path=Path("unused-gas"), gas_evidence_sha256="0" * 64,
            tax_evidence_path=Path("unused-tax"), tax_evidence_sha256="0" * 64,
            kind="arb", tax_state="known_zero_tax", gas_includes_l1=True, bridge_binding=self.items[0],
            bridge_final_sha256=tightened["transformed_sha256"], bridge_min_profit_wei=self.proof["min_profit_wei"],
            bridge_max_block=tightened["transformed_max_block"], bridge_original_sha256=tightened["original_sha256"],
            bridge_observed_head=self.proof["block"])
        with self.assertRaises(runtime.GateFailure) as caught:
            runtime.validate_intent(intent, SimpleNamespace(chain_id=runtime.CHAIN_ID), now_epoch=deadline - 1)
        self.assertEqual(error_code(caught.exception), "BRIDGE_TRANSFORMED_CALLDATA_MISMATCH")

    def test_posthoc_gate_rebuilds_every_would_record_with_frozen_bridge(self):
        doc = {
            "schema": runtime.EVIDENCE_SCHEMA, "type": "posthoc_lite", "status": "pass",
            "candidate_sha256": "1" * 64, "window_start_utc": runtime.AUTH_START_UTC,
            "window_end_utc": runtime.AUTH_END_UTC, "origin": "primary",
            "would_count": 2, "net_positive_count": 2,
            "calldata_bridge_records": self.items,
        }
        with mock.patch.object(runtime, "_verify_evidence_source_files", return_value=None):
            runtime._validate_evidence_doc("posthoc_lite", doc, digest="1" * 64,
                                           config=SimpleNamespace(), now_utc="2026-10-16T00:00:00Z",
                                           allow_fixture=False)

    def test_posthoc_gate_rejects_missing_or_incomplete_bridge_records(self):
        base = {
            "schema": runtime.EVIDENCE_SCHEMA, "type": "posthoc_lite", "status": "pass",
            "candidate_sha256": "2" * 64, "window_start_utc": runtime.AUTH_START_UTC,
            "window_end_utc": runtime.AUTH_END_UTC, "origin": "primary",
            "would_count": 2, "net_positive_count": 2,
        }
        with mock.patch.object(runtime, "_verify_evidence_source_files", return_value=None):
            with self.assertRaises(runtime.GateFailure) as missing:
                runtime._validate_evidence_doc("posthoc_lite", base, digest="2" * 64,
                                               config=SimpleNamespace(), now_utc="2026-10-16T00:00:00Z",
                                               allow_fixture=False)
            incomplete = dict(base, calldata_bridge_records=[self.items[0]])
            with self.assertRaises(runtime.GateFailure) as short:
                runtime._validate_evidence_doc("posthoc_lite", incomplete, digest="2" * 64,
                                               config=SimpleNamespace(), now_utc="2026-10-16T00:00:00Z",
                                               allow_fixture=False)
        self.assertEqual(error_code(missing.exception), "POSTHOC_BRIDGE_BINDING_INVALID")
        self.assertEqual(error_code(short.exception), "POSTHOC_BRIDGE_BINDING_COUNT_MISMATCH")

if __name__ == "__main__":
    unittest.main()
