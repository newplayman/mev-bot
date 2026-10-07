#!/usr/bin/env python3
"""tools/tri3/test_forward_summary.py

Unit tests for tri3 forward diagnostic summary CLI.
Covers bounded streams, net_usd isolation, degenerate criteria, and non-additive metrics.
"""

from __future__ import annotations

import json
import math
import os
import tempfile
import unittest

from tools.tri3.forward_summary import (
    DecisionsAnalyzer,
    StatsAnalyzer,
    assemble_verdicts,
    is_finite_number,
    run_pipeline,
    stream_bounded_lines,
)


class TestForwardSummary(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.mkdtemp(prefix="tri3_test_")

    def tearDown(self) -> None:
        # Preserve fixtures on external disk: user forbids any file deletion.
        pass

    def test_incomplete_rows_with_high_net_do_not_enter_complete_positive(self) -> None:
        """Incomplete rows with high net_usd must NOT enter complete positive counts or samples."""
        analyzer = DecisionsAnalyzer()
        row_incomplete = {
            "block": 82425967,
            "block_ts": 1791371336.6,
            "state_complete": False,
            "state_incomplete_reason": "MISSING_LOCAL_MARKET_REFERENCE",
            "net_usd": 99999.99,
            "hooked_skipped": 152,
        }
        analyzer.feed_line(json.dumps(row_incomplete))

        data = analyzer.export_dict()
        self.assertEqual(data["state_complete_true_count"], 0)
        self.assertEqual(data["state_complete_false_count"], 1)
        self.assertEqual(data["complete_net_known_count"], 0)
        self.assertEqual(data["complete_net_positive_count"], 0)
        self.assertEqual(data["positive_sample_count"], 0)
        self.assertEqual(len(data["positive_samples"]), 0)
        # Incomplete isolation
        self.assertEqual(data["incomplete_net_positive_count"], 1)

    def test_null_or_nonfinite_net_missing(self) -> None:
        """Null or non-finite net_usd must be recorded as missing, not treated as 0 or valid."""
        self.assertFalse(is_finite_number(None))
        self.assertFalse(is_finite_number("NaN"))
        self.assertFalse(is_finite_number(float("nan")))
        self.assertFalse(is_finite_number(float("inf")))
        self.assertFalse(is_finite_number(True))  # bool must not be treated as int

        analyzer = DecisionsAnalyzer()
        test_rows = [
            {"block": 1, "state_complete": True, "net_usd": None},
            {"block": 2, "state_complete": True, "net_usd": float("nan")},
            {"block": 3, "state_complete": True, "net_usd": float("inf")},
            {"block": 4, "state_complete": True, "net_usd": "non_numeric"},
        ]
        for r in test_rows:
            analyzer.feed_line(json.dumps(r))

        data = analyzer.export_dict()
        self.assertEqual(data["state_complete_true_count"], 4)
        self.assertEqual(data["complete_net_known_count"], 0)
        self.assertEqual(data["complete_net_missing_count"], 4)
        self.assertEqual(data["complete_net_positive_count"], 0)
        self.assertEqual(data["complete_net_zero_count"], 0)
        self.assertEqual(data["complete_net_negative_count"], 0)

    def test_partial_trailing_row_excluded(self) -> None:
        """Partial trailing row missing terminating newline within the bounded byte prefix must be dropped."""
        file_path = os.path.join(self.temp_dir, "decisions_with_partial.jsonl")
        complete_line_1 = json.dumps({"block": 100, "state_complete": True, "net_usd": 1.5}) + "\n"
        complete_line_2 = json.dumps({"block": 101, "state_complete": True, "net_usd": -0.5}) + "\n"
        partial_line = '{"block": 102, "state_complete": True, "net_usd": 99.0'  # Incomplete, no newline

        with open(file_path, "wb") as f:
            f.write(complete_line_1.encode("utf-8"))
            f.write(complete_line_2.encode("utf-8"))
            f.write(partial_line.encode("utf-8"))

        prov_box, line_iter = stream_bounded_lines(file_path)
        lines = list(line_iter)

        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0][0], 1)
        self.assertEqual(lines[1][0], 2)
        self.assertTrue(prov_box["trailing_partial_line_dropped"])
        self.assertEqual(prov_box["trailing_partial_bytes_dropped"], len(partial_line.encode("utf-8")))
        self.assertEqual(prov_box["complete_lines_count"], 2)

    def test_changing_complete_positive_to_negative_changes_counts(self) -> None:
        """Dynamic formula: swapping positive net to negative changes counts and flips verdict."""
        # Dataset 1: Positive net
        a1 = DecisionsAnalyzer()
        a1.feed_line(json.dumps({"block": 10, "state_complete": True, "net_usd": 12.34}))
        d1 = a1.export_dict()
        self.assertEqual(d1["complete_net_positive_count"], 1)
        self.assertEqual(d1["complete_net_negative_count"], 0)
        v1 = assemble_verdicts(None, d1, None, {"status": "MISSING"})
        self.assertEqual(v1["net_verdict_key"], "POSITIVE_CANDIDATE_OBSERVED")
        self.assertIn("观测到正收益候选", v1["net_verdict_text"])

        # Dataset 2: Negative net
        a2 = DecisionsAnalyzer()
        a2.feed_line(json.dumps({"block": 10, "state_complete": True, "net_usd": -12.34}))
        d2 = a2.export_dict()
        self.assertEqual(d2["complete_net_positive_count"], 0)
        self.assertEqual(d2["complete_net_negative_count"], 1)
        v2 = assemble_verdicts(None, d2, None, {"status": "MISSING"})
        self.assertEqual(v2["net_verdict_key"], "NO_POSITIVE_CANDIDATE_OBSERVED")
        self.assertIn("未观测到正净额报价", v2["net_verdict_text"])
        self.assertNotIn("50%", v2["net_verdict_text"])

    def test_repeated_hooked_skipped_not_additive(self) -> None:
        """hooked_skipped repeated across rows is NOT additive: must report min/max/range only."""
        analyzer = DecisionsAnalyzer()
        rows = [
            {"block": 1, "hooked_skipped": 152},
            {"block": 2, "hooked_skipped": 152},
            {"block": 3, "hooked_skipped": 152},
        ]
        for r in rows:
            analyzer.feed_line(json.dumps(r))

        data = analyzer.export_dict()
        self.assertEqual(data["hooked_skipped_min"], 152)
        self.assertEqual(data["hooked_skipped_max"], 152)
        self.assertEqual(data["hooked_skipped_range"], 0)
        self.assertEqual(data["hooked_skipped_latest"], 152)

    def test_empty_stats_missing(self) -> None:
        """Empty or absent stats input must report MISSING status, not zeroed values."""
        stats_file = os.path.join(self.temp_dir, "empty_stats.jsonl")
        with open(stats_file, "w", encoding="utf-8") as f:
            f.write("")

        _, line_iter = stream_bounded_lines(stats_file)
        analyzer = StatsAnalyzer(max_rps_configured=25.0)
        for _, l in line_iter:
            analyzer.feed_line(l)

        data = analyzer.export_dict()
        self.assertEqual(data["status"], "MISSING")
        self.assertIsNone(data["latest_fwd_total"])
        self.assertIsNone(data["latest_rps_60s"])
        self.assertIsNone(data["latest_errors"])
        self.assertIsNone(data["latest_last_lag_s"])

    def test_degenerate_verdict_when_n_complete_zero(self) -> None:
        """When known complete net denominator is 0, verdict must be DEGENERATE and excluded."""
        analyzer = DecisionsAnalyzer()
        analyzer.feed_line(json.dumps({"block": 1, "state_complete": False, "net_usd": 10.0}))
        data = analyzer.export_dict()

        verdicts = assemble_verdicts(None, data, None, {"status": "MISSING"})
        self.assertTrue(verdicts["is_degenerate"])
        self.assertEqual(verdicts["net_verdict_key"], "DEGENERATE")
        self.assertIn("DEGENERATE", verdicts["degenerate_reason"])
        self.assertEqual(verdicts["action_verdict"], "CONTINUE_OBSERVE (继续观察)")

    def test_pipeline_e2e_json_and_md_written(self) -> None:
        """End-to-end pipeline run verifies JSON and Markdown output files created."""
        dec_file = os.path.join(self.temp_dir, "dec.jsonl")
        stats_file = os.path.join(self.temp_dir, "stats.jsonl")
        out_dir = os.path.join(self.temp_dir, "out")

        with open(dec_file, "w", encoding="utf-8") as f:
            f.write(json.dumps({
                "block": 82425967,
                "block_ts": 1791371336.6,
                "state_complete": True,
                "net_usd": 1.25,
                "hooked_skipped": 152,
            }) + "\n")

        with open(stats_file, "w", encoding="utf-8") as f:
            f.write(json.dumps({
                "ts": 1791390670.0,
                "fwd_total": 390,
                "rps_60s": 6.5,
                "rps_avg": 6.5,
                "paused_s_total": 0,
                "paused_now": False,
                "errors": 0,
                "denied": 0,
                "last_lag_s": 0.96,
            }) + "\n")

        summary_json, md_text = run_pipeline(
            decisions_path=dec_file,
            stats_path=stats_file,
            out_dir=out_dir,
            max_rps=25.0,
        )

        self.assertTrue(os.path.exists(os.path.join(out_dir, "summary.json")))
        self.assertTrue(os.path.exists(os.path.join(out_dir, "summary.md")))
        self.assertEqual(summary_json["decisions_metrics"]["complete_net_positive_count"], 1)
        self.assertEqual(summary_json["stats_metrics"]["latest_fwd_total"], 390)
        self.assertIn("# TRI3 转发诊断分析报告", md_text)
        self.assertIn("6.5", md_text)


if __name__ == "__main__":
    unittest.main()
