from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from scripts.liq_wsnet.r046_budget_prepare import prepare

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "ops/t2/liq/T001/R041-LIVE-EVIDENCE"


class R046BudgetPrepareTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="r046-budget-test-", dir=os.environ.get("TMPDIR")))
        self.source = self.temp / "source"
        shutil.copytree(SOURCE, self.source)

    def test_pinned_evidence_builds_all_twenty_receipt_closures(self):
        out = self.temp / "out"
        result = prepare(self.source, out, "2026-10-11", today="2026-10-11")
        proof = json.loads(result["proof"].read_text())
        self.assertEqual(proof["r041_settled_count"], 20)
        self.assertEqual([x["nonce"] for x in proof["r041_receipt_checks"]], list(range(236, 256)))
        self.assertEqual(str(result["prior_cumulative"] + result["r041_spend"]), "0.0627742242384663010")
        self.assertEqual(len(json.loads(result["closure"].read_text())["derived_settlements"]), 21)

    def test_missing_receipt_is_unknown(self):
        path = self.source / "canonical-evidence.json"
        doc = json.loads(path.read_text())
        doc["receipts"].pop(next(iter(doc["receipts"])))
        path.write_text(json.dumps(doc))
        with self.assertRaisesRegex(ValueError, "UNKNOWN: nonce 236 canonical receipt absent"):
            prepare(self.source, self.temp / "out", "2026-10-11", today="2026-10-11")

    def test_incorrect_journal_spend_is_unknown(self):
        path = self.source / "journal-r041-live.jsonl"
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        for row in rows:
            if row.get("status") == "SETTLED" and row.get("nonce") == 236:
                row["spend_usd"] = "0.001"
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))
        with self.assertRaisesRegex(ValueError, "UNKNOWN: nonce 236 calculated spend differs"):
            prepare(self.source, self.temp / "out", "2026-10-11", today="2026-10-11")

    def test_missing_source_artifact_is_unknown(self):
        with self.assertRaisesRegex(ValueError, "UNKNOWN: missing pinned input"):
            prepare(self.temp / "absent-source", self.temp / "out", "2026-10-11", today="2026-10-11")


if __name__ == "__main__":
    unittest.main()
