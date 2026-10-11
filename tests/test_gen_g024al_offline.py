import hashlib
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from tools.onchain_research.gen_g024al_offline import (
    DEFAULT_ROOT, audit, checked_body, event_kind,
    index_samples, load_ledger,
)


class XLayerOfflineEvidenceTests(unittest.TestCase):
    def test_frozen_real_input_replays_50_authenticated_samples(self):
        ledger = load_ledger(DEFAULT_ROOT)
        rows, meta = index_samples(DEFAULT_ROOT, ledger)
        self.assertEqual(len(rows), 50)
        self.assertEqual(meta["candidate_count"], 219)
        self.assertEqual(meta["successful_window"]["window"]["actual_seconds"], 3600)
        self.assertTrue(all(r["tx"] != "UNKNOWN" for r in rows))
        self.assertTrue(all(sum(e["eventKind"] in ("v2_swap", "v3_swap") for e in r["events"]) >= 2 for r in rows))
        temp_root = Path(tempfile.mkdtemp(prefix="g024al-real-audit-", dir=os.environ.get("TMPDIR")))
        report = audit(DEFAULT_ROOT, temp_root / "out")
        self.assertEqual(report["strict_swap_event_count"], 134)
        self.assertEqual(report["sample_denominator"], 50)
        self.assertEqual(report["reconstructed_candidate_count"], 219)

    def _isolated_root(self):
        # Keep fixtures outside the repo and deliberately leave them in place; tests
        # never unlink a source, evidence, or temporary file.
        temp_root = Path(tempfile.mkdtemp(prefix="g024al-e2e-", dir=os.environ.get("TMPDIR")))
        root = temp_root / "root"
        source_run = DEFAULT_ROOT / "runs/2026-10-11T005037.228914+0000/xlayer"
        target_run = root / "runs/2026-10-11T005037.228914+0000/xlayer"
        target_run.mkdir(parents=True)
        for source in source_run.iterdir():
            if source.is_file(): shutil.copy2(source, target_run / source.name)
        (root / "ledger").mkdir()
        shutil.copy2(DEFAULT_ROOT / "ledger/xlayer.jsonl", root / "ledger/xlayer.jsonl")
        (root / "actualstdout").mkdir()
        for name in ("run-2026-10-11T005424.651602+0000.json", "run-2026-10-11T005016.395397+0000.json"):
            shutil.copy2(DEFAULT_ROOT / "actualstdout" / name, root / "actualstdout" / name)
        return root, temp_root

    def test_production_audit_rejects_tampered_candidate_receipt_and_tx_copies(self):
        source_dir = DEFAULT_ROOT / "runs/2026-10-11T005037.228914+0000/xlayer"
        source = next(source_dir.glob("*.json"))
        for mutation in ("receipt.data", "receipt.from", "receipt.to", "tx.value"):
            with self.subTest(mutation=mutation):
                root, temp_root = self._isolated_root()
                target = root / "runs/2026-10-11T005037.228914+0000/xlayer" / source.name
                obj = json.loads(target.read_text())
                if mutation == "receipt.data":
                    data = obj["receipt"]["logs"][0]["data"]
                    obj["receipt"]["logs"][0]["data"] = ("0x" + ("0" if data[2] != "0" else "1") + data[3:])
                elif mutation.startswith("receipt."):
                    key = mutation.split(".", 1)[1]
                    obj["receipt"][key] = "0x" + "00" * 20
                else:
                    obj["tx"]["value"] = "0x1" if obj["tx"].get("value") != "0x1" else "0x2"
                target.write_text(json.dumps(obj))
                with self.assertRaisesRegex(ValueError, "copy differs"):
                    audit(root, temp_root / "out")

    def test_production_audit_rejects_missing_duplicate_or_conflicting_candidate_copy(self):
        for mode in ("missing", "duplicate", "conflict"):
            with self.subTest(mode=mode):
                root, temp_root = self._isolated_root()
                run_dir = root / "runs/2026-10-11T005037.228914+0000/xlayer"
                candidate = next(run_dir.glob("*.json"))
                if mode == "missing":
                    held = candidate.with_suffix(".json.held")
                    candidate.rename(held)
                    with self.assertRaisesRegex(ValueError, "candidate copy count"):
                        audit(root, temp_root / "out")
                    held.rename(candidate)
                else:
                    duplicate = run_dir / "duplicate.json"
                    obj = json.loads(candidate.read_text())
                    if mode == "conflict":
                        obj["receipt"]["from"] = "0x" + "00" * 20
                        duplicate.write_text(json.dumps(obj))
                    else:
                        shutil.copy2(candidate, duplicate)
                    message = "conflicting candidate copies" if mode == "conflict" else "duplicate candidate copy"
                    with self.assertRaisesRegex(ValueError, message):
                        audit(root, temp_root / "out")

    def test_missing_body_or_bad_sha_fails_explicitly(self):
        root = Path(tempfile.mkdtemp(prefix="g024al-body-", dir=os.environ.get("TMPDIR")))
        body = root / "body.json"; body.write_text('{"result":null}')
        entry = {"raw_path": str(body), "raw_sha256": "0" * 64}
        with self.assertRaisesRegex(ValueError, "SHA mismatch"):
            checked_body(root, entry)
        entry["raw_sha256"] = hashlib.sha256(body.read_bytes()).hexdigest()
        held = body.with_suffix(".json.held")
        body.rename(held)
        try:
            with self.assertRaisesRegex(ValueError, "raw body missing"):
                checked_body(root, entry)
        finally:
            held.rename(body)

    def test_shape_filter_rejects_malformed_swap(self):
        log = {"address": "0x" + "11" * 20, "topics": ["0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822", "0x"+"00"*32, "0x"+"00"*32], "data": "0x00", "blockNumber": "0x1", "logIndex": "0x0", "transactionHash": "0x"+"22"*32}
        self.assertEqual(event_kind(log), ("malformed", "bad_data"))


if __name__ == "__main__":
    unittest.main()
