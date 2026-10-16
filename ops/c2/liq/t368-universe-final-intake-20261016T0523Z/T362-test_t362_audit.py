#!/usr/bin/env python3
import hashlib
import importlib.util
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CANDIDATE = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-universe-quality-r2-20261016T035544Z/evidence-20261016T035544Z")
RUN_DIR = ROOT / "test-run-T362-v1"
spec = importlib.util.spec_from_file_location("audit_impl", ROOT / "audit_t362_v4.py")
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)

class AuditMutationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.analysis = json.loads((ROOT / "analysis_final.json").read_text(encoding="utf-8"))
        cls.public = json.loads((ROOT / "coverage_public.json").read_text(encoding="utf-8"))
        cls.universe = json.loads((CANDIDATE / "universe.json").read_text(encoding="utf-8"))
        cls.keys = audit.supported_registry(cls.universe)
        cls.excluded = audit.excluded_registry(cls.universe)
        cls.before = audit.analyze_coverage(cls.public, cls.keys, cls.excluded)
        cls.before_complete = cls.before["all_events"]["complete"]
        cls.selected = None
        for event in cls.before["events"]:
            if event["coverage"] != "complete":
                continue
            for route in event["routes"]:
                for leg in route["legs"]:
                    key = (leg["kind"], leg["address"], leg["pool_id"])
                    if leg["supported"] and key in set(cls.keys):
                        cls.selected = key
                        break
                if cls.selected:
                    break
            if cls.selected:
                break
        if cls.selected is None:
            raise AssertionError("no supported pool in a complete event")
        cls.mutated_keys = [key for key in cls.keys if key != cls.selected]
        cls.after = audit.analyze_coverage(cls.public, cls.mutated_keys, cls.excluded)
        before_registry = [{"kind": k, "address": a, "pool_id": p} for k, a, p in cls.keys]
        after_registry = [{"kind": k, "address": a, "pool_id": p} for k, a, p in cls.mutated_keys]
        with (RUN_DIR / "registry_original.json").open("x", encoding="utf-8") as stream:
            json.dump(before_registry, stream, sort_keys=True, separators=(",", ":"))
        with (RUN_DIR / "registry_without_one_used_pool.json").open("x", encoding="utf-8") as stream:
            json.dump(after_registry, stream, sort_keys=True, separators=(",", ":"))
        mutation = {
            "removed_key": {"kind": cls.selected[0], "address": cls.selected[1], "pool_id": cls.selected[2]},
            "before_complete": cls.before["all_events"]["complete"],
            "after_complete": cls.after["all_events"]["complete"],
            "before_partial": cls.before["all_events"]["partial"],
            "after_partial": cls.after["all_events"]["partial"],
            "before_missing": cls.before["all_events"]["missing"],
            "after_missing": cls.after["all_events"]["missing"],
            "coverage_decreased": cls.after["all_events"]["complete"] < cls.before["all_events"]["complete"],
        }
        with (RUN_DIR / "coverage_mutation.json").open("x", encoding="utf-8") as stream:
            json.dump(mutation, stream, sort_keys=True, indent=2)
            stream.write("\n")
        manifest = json.loads((CANDIDATE / "manifest.json").read_text(encoding="utf-8"))
        expected = next(x["sha256"] for x in manifest["inputs"] if x["name"] == "v2_fee_table")
        original_path = CANDIDATE / "v2_fee_table.toml"
        original = original_path.read_bytes()
        changed = bytes([original[0] ^ 1]) + original[1:]
        with (RUN_DIR / "v2_fee_table_one_byte_changed.toml").open("xb") as stream:
            stream.write(changed)
        original_sha = hashlib.sha256(original).hexdigest()
        changed_sha = hashlib.sha256(changed).hexdigest()
        sha_change = {
            "input_name": "v2_fee_table",
            "expected_sha256": expected,
            "original_sha256": original_sha,
            "mutated_sha256": changed_sha,
            "changed_byte_index": 0,
            "byte_before": original[0],
            "byte_after": changed[0],
            "original_matches_manifest": original_sha == expected,
            "mutated_matches_manifest": changed_sha == expected,
            "sha_diff_detected": changed_sha != original_sha,
            "mismatch_status": "MISMATCH" if changed_sha != expected else "MATCH",
        }
        with (RUN_DIR / "sha_mutation.json").open("x", encoding="utf-8") as stream:
            json.dump(sha_change, stream, sort_keys=True, indent=2)
            stream.write("\n")
        cls.sha_change = sha_change
        cls.mutation = mutation

    def test_removing_used_pool_decreases_complete_coverage(self):
        self.assertGreater(self.before_complete, self.after["all_events"]["complete"])
        self.assertTrue(self.mutation["coverage_decreased"])

    def test_one_byte_input_change_changes_sha_and_mismatches_manifest(self):
        self.assertTrue(self.sha_change["original_matches_manifest"])
        self.assertTrue(self.sha_change["sha_diff_detected"])
        self.assertFalse(self.sha_change["mutated_matches_manifest"])
        self.assertEqual(self.sha_change["mismatch_status"], "MISMATCH")

    def test_event_classes_partition_population(self):
        counts = self.analysis["coverage"]["all_events"]
        self.assertEqual(counts["complete"] + counts["partial"] + counts["missing"], counts["n"])
        self.assertEqual(counts["n"], 203)

    def test_no_daily_bucket_is_degenerate(self):
        self.assertTrue(all(row["n"] >= 5 and not row["degenerate"] for row in self.analysis["coverage"]["daily"]))

if __name__ == "__main__":
    unittest.main(verbosity=2)
