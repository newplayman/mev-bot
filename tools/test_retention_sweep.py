#!/usr/bin/env python3
"""
Unit tests for tools/retention_sweep.py (R18-O1).
Zero-network: builds a synthetic data_dir/segments + manifest.json and checks
the plan/apply behavior purely against tmp-dir state.
"""

import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.retention_sweep import (
    plan_sweep,
    apply_sweep,
    load_manifest_timestamps,
    main as sweep_main,
)


def iso(dt: datetime) -> str:
    return dt.isoformat()


class TestRetentionSweep(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.data_dir = Path(self._tmp.name) / "bsc_forward"
        self.segments_dir = self.data_dir / "segments"
        self.segments_dir.mkdir(parents=True, exist_ok=True)
        self.now = datetime(2026, 9, 27, 12, 0, 0, tzinfo=timezone.utc)

    def _write_segment(self, filename: str, content: bytes = b"fake-gzip-bytes") -> Path:
        p = self.segments_dir / filename
        p.write_bytes(content)
        return p

    def _write_manifest(self, sealed_segments=None, truncated_segments=None):
        manifest = {
            "schema_version": "bsc-forward-manifest/1.0",
            "sealed_segments": sealed_segments or [],
            "truncated_segments": truncated_segments or [],
        }
        with open(self.data_dir / "manifest.json", "w", encoding="utf-8") as f:
            json.dump(manifest, f)

    # 1. Dry run is the default and never touches disk.
    def test_dry_run_is_default_and_moves_nothing(self):
        old_name = "segment_20260101_00_seq0001.jsonl.gz.sealed"
        self._write_segment(old_name)
        self._write_manifest(
            sealed_segments=[{"filename": old_name, "sealed_at_utc": iso(self.now - timedelta(days=30))}]
        )

        plan = plan_sweep(self.data_dir, days=14.0, now=self.now)
        self.assertEqual(len(plan), 1)
        self.assertEqual(plan[0]["path"].name, old_name)
        self.assertGreaterEqual(plan[0]["age_days"], 14.0)

        # File must still be exactly where it was -- plan_sweep is read-only.
        self.assertTrue((self.segments_dir / old_name).exists())

    # 2. Segments younger than the retention window are never planned.
    def test_recent_segment_not_planned(self):
        recent_name = "segment_20260927_10_seq0002.jsonl.gz.sealed"
        self._write_segment(recent_name)
        self._write_manifest(
            sealed_segments=[{"filename": recent_name, "sealed_at_utc": iso(self.now - timedelta(days=1))}]
        )

        plan = plan_sweep(self.data_dir, days=14.0, now=self.now)
        self.assertEqual(plan, [])

    # 3. --apply actually moves old segments and leaves recent ones in place.
    def test_apply_moves_old_leaves_recent(self):
        old_name = "segment_20260101_00_seq0001.jsonl.gz.sealed"
        recent_name = "segment_20260927_10_seq0002.jsonl.gz.sealed"
        self._write_segment(old_name, b"old-payload")
        self._write_segment(recent_name, b"recent-payload")
        self._write_manifest(
            sealed_segments=[
                {"filename": old_name, "sealed_at_utc": iso(self.now - timedelta(days=30))},
                {"filename": recent_name, "sealed_at_utc": iso(self.now - timedelta(days=1))},
            ]
        )

        cold_dir = self.data_dir / "cold_segments"
        plan = plan_sweep(self.data_dir, days=14.0, now=self.now)
        moved = apply_sweep(plan, cold_dir)

        self.assertEqual(len(moved), 1)
        self.assertFalse((self.segments_dir / old_name).exists(), "old segment must be gone from segments/")
        self.assertTrue((cold_dir / old_name).exists(), "old segment must now be in cold_dir")
        self.assertEqual((cold_dir / old_name).read_bytes(), b"old-payload")

        self.assertTrue((self.segments_dir / recent_name).exists(), "recent segment must be untouched")
        self.assertFalse((cold_dir / recent_name).exists())

    # 4. Never deletes: total byte count across segments_dir + cold_dir is
    # conserved across an apply run (nothing vanishes).
    def test_apply_never_deletes_only_moves(self):
        names = [f"segment_2026010{i}_00_seq000{i}.jsonl.gz.sealed" for i in range(1, 4)]
        payloads = [f"payload-{i}".encode() for i in range(1, 4)]
        for n, payload in zip(names, payloads):
            self._write_segment(n, payload)
        self._write_manifest(
            sealed_segments=[
                {"filename": n, "sealed_at_utc": iso(self.now - timedelta(days=40))} for n in names
            ]
        )

        total_bytes_before = sum(len(p) for p in payloads)
        cold_dir = self.data_dir / "cold_segments"
        plan = plan_sweep(self.data_dir, days=14.0, now=self.now)
        apply_sweep(plan, cold_dir)

        total_bytes_after = sum(p.stat().st_size for p in self.segments_dir.glob("*.sealed"))
        total_bytes_after += sum(p.stat().st_size for p in cold_dir.glob("*.sealed"))
        self.assertEqual(total_bytes_before, total_bytes_after)
        self.assertEqual(list(self.segments_dir.glob("*.sealed")), [])

    # 5. ".sealed.truncated" segments are never swept, however old they are.
    def test_truncated_segments_never_swept(self):
        truncated_name = "segment_20260101_00_seq0009.jsonl.gz.sealed.truncated"
        self._write_segment(truncated_name)
        self._write_manifest(
            truncated_segments=[
                {"filename": truncated_name, "recovered_at_utc": iso(self.now - timedelta(days=100))}
            ]
        )

        plan = plan_sweep(self.data_dir, days=14.0, now=self.now)
        self.assertEqual(plan, [])
        cold_dir = self.data_dir / "cold_segments"
        apply_sweep(plan, cold_dir)
        self.assertTrue((self.segments_dir / truncated_name).exists())

    # 6. Falls back to file mtime when a segment has no manifest entry.
    def test_missing_manifest_entry_falls_back_to_mtime(self):
        orphan_name = "segment_20251201_00_seq0005.jsonl.gz.sealed"
        p = self._write_segment(orphan_name)
        old_mtime = (self.now - timedelta(days=20)).timestamp()
        os.utime(p, (old_mtime, old_mtime))
        self._write_manifest(sealed_segments=[])  # no entry for orphan_name

        plan = plan_sweep(self.data_dir, days=14.0, now=self.now)
        self.assertEqual(len(plan), 1)
        self.assertEqual(plan[0]["path"].name, orphan_name)

    # 7. No manifest.json at all -> everything falls back to mtime, no crash.
    def test_no_manifest_file_does_not_crash(self):
        name = "segment_20251201_00_seq0006.jsonl.gz.sealed"
        p = self._write_segment(name)
        old_mtime = (self.now - timedelta(days=20)).timestamp()
        os.utime(p, (old_mtime, old_mtime))
        # No manifest.json written at all.
        self.assertEqual(load_manifest_timestamps(self.data_dir), {})

        plan = plan_sweep(self.data_dir, days=14.0, now=self.now)
        self.assertEqual(len(plan), 1)

    # 8. Never overwrites an existing cold_dir file with the same name.
    def test_apply_skips_existing_destination_without_overwriting(self):
        name = "segment_20260101_00_seq0001.jsonl.gz.sealed"
        self._write_segment(name, b"new-data-should-not-clobber")
        self._write_manifest(
            sealed_segments=[{"filename": name, "sealed_at_utc": iso(self.now - timedelta(days=30))}]
        )
        cold_dir = self.data_dir / "cold_segments"
        cold_dir.mkdir(parents=True)
        (cold_dir / name).write_bytes(b"already-here-do-not-touch")

        plan = plan_sweep(self.data_dir, days=14.0, now=self.now)
        moved = apply_sweep(plan, cold_dir)

        self.assertEqual(moved, [])
        self.assertEqual((cold_dir / name).read_bytes(), b"already-here-do-not-touch")
        # Source is left in place rather than silently lost.
        self.assertTrue((self.segments_dir / name).exists())

    # 9. Empty / nonexistent segments_dir plans nothing and does not crash.
    def test_missing_segments_dir_plans_nothing(self):
        empty_data_dir = self.data_dir.parent / "no_segments_here"
        plan = plan_sweep(empty_data_dir, days=14.0, now=self.now)
        self.assertEqual(plan, [])

    # 10. End-to-end CLI: dry run by default, --apply actually moves.
    def test_cli_dry_run_then_apply(self):
        old_name = "segment_20260101_00_seq0001.jsonl.gz.sealed"
        self._write_segment(old_name)
        self._write_manifest(
            sealed_segments=[{"filename": old_name, "sealed_at_utc": iso(self.now - timedelta(days=30))}]
        )
        cold_dir = self.data_dir / "cold_segments"

        rc = sweep_main(["--data-dir", str(self.data_dir), "--cold-dir", str(cold_dir), "--days", "14"])
        self.assertEqual(rc, 0)
        self.assertTrue((self.segments_dir / old_name).exists(), "dry run (no --apply) must not move anything")

        rc = sweep_main(
            ["--data-dir", str(self.data_dir), "--cold-dir", str(cold_dir), "--days", "14", "--apply"]
        )
        self.assertEqual(rc, 0)
        self.assertFalse((self.segments_dir / old_name).exists())
        self.assertTrue((cold_dir / old_name).exists())


if __name__ == "__main__":
    unittest.main()
