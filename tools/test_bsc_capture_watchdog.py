#!/usr/bin/env python3
"""
Unit tests for tools/bsc_capture_watchdog.py (external read-only watchdog).
Zero-network: builds synthetic status-file payloads and checks the verdict
logic purely as a function of the numbers in them, plus that main() never
touches anything beyond reading the given --status-file.
"""

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.bsc_capture_watchdog import (
    evaluate,
    main as watchdog_main,
    load_truncated_segment_count,
    load_watchdog_state,
    save_watchdog_state_atomic,
)


def iso(dt: datetime) -> str:
    return dt.isoformat()


class TestEvaluate(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 9, 24, 15, 0, 0, tzinfo=timezone.utc)

    def _status(self, updated_at, last_header_age_sec=0.0, reconnect_rate_per_min=0.0, disk_guard_tripped=False):
        return {
            "updated_at_utc": iso(updated_at),
            "disk_guard_tripped": disk_guard_tripped,
            "free_disk_gb": 100.0,
            "min_free_gb_threshold": 20.0,
            "watchdog": {
                "last_header_age_sec": last_header_age_sec,
                "reconnect_rate_per_min": reconnect_rate_per_min,
            },
        }

    def test_healthy_status_is_ok(self):
        status = self._status(self.now - timedelta(seconds=5), last_header_age_sec=3.0, reconnect_rate_per_min=0.0)
        result = evaluate(status, self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0, reconnect_storm_per_min=10.0)
        self.assertEqual(result["overall"], "OK")
        self.assertEqual(result["reasons"], [])
        self.assertEqual(result["checks"]["heartbeat_stale"]["status"], "OK")
        self.assertEqual(result["checks"]["head_stale"]["status"], "OK")

    def test_stale_heartbeat_is_stale(self):
        """Process itself looks dead: updated_at_utc is old."""
        status = self._status(self.now - timedelta(seconds=400), last_header_age_sec=3.0)
        result = evaluate(status, self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0, reconnect_storm_per_min=10.0)
        self.assertEqual(result["overall"], "STALE")
        self.assertIn("heartbeat_stale", result["reasons"])
        self.assertTrue(any("hung" in a or "crashed" in a for a in result["suggested_actions"]))

    def test_fresh_heartbeat_but_stale_head_is_the_round4_failure_mode(self):
        """This is the exact bug this task is fixing: heartbeat is fresh
        (updated_at_utc just now) but last_header_age_sec is way past
        threshold -- the process is alive and ticking but data has stopped."""
        status = self._status(self.now - timedelta(seconds=2), last_header_age_sec=4380.0)  # 73 minutes
        result = evaluate(status, self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0, reconnect_storm_per_min=10.0)
        self.assertEqual(result["overall"], "STALE")
        self.assertIn("head_stale", result["reasons"])
        self.assertNotIn("heartbeat_stale", result["reasons"])
        self.assertEqual(result["checks"]["heartbeat_stale"]["status"], "OK")

    def test_reconnect_storm_is_warn_not_stale(self):
        status = self._status(self.now - timedelta(seconds=2), last_header_age_sec=3.0, reconnect_rate_per_min=25.0)
        result = evaluate(status, self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0, reconnect_storm_per_min=10.0)
        self.assertEqual(result["overall"], "WARN")
        self.assertIn("reconnect_storm", result["reasons"])

    def test_disk_guard_tripped_is_warn(self):
        status = self._status(self.now - timedelta(seconds=2), last_header_age_sec=3.0, disk_guard_tripped=True)
        result = evaluate(status, self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0, reconnect_storm_per_min=10.0)
        self.assertEqual(result["overall"], "WARN")
        self.assertIn("disk_guard_tripped", result["reasons"])

    def test_missing_watchdog_block_reports_unknown_not_a_false_ok(self):
        """An older status file (pre-watchdog upgrade) must not be silently
        reported as healthy just because nothing said otherwise."""
        status = {
            "updated_at_utc": iso(self.now - timedelta(seconds=2)),
            "disk_guard_tripped": False,
        }
        result = evaluate(status, self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0, reconnect_storm_per_min=10.0)
        self.assertEqual(result["checks"]["head_stale"]["status"], "UNKNOWN")
        self.assertEqual(result["checks"]["reconnect_storm"]["status"], "UNKNOWN")
        # Heartbeat itself is fine, so overall must not be STALE/WARN purely
        # from the unknown fields.
        self.assertEqual(result["overall"], "OK")

    def test_boundary_is_computed_not_hardcoded(self):
        """Flip the threshold and the verdict must flip with it -- proves the
        check is a real comparison, not a fixed conclusion string."""
        status = self._status(self.now - timedelta(seconds=2), last_header_age_sec=100.0)
        result_pass = evaluate(status, self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0, reconnect_storm_per_min=10.0)
        result_fail = evaluate(status, self.now, stale_heartbeat_sec=180.0, stale_head_sec=50.0, reconnect_storm_per_min=10.0)
        self.assertEqual(result_pass["checks"]["head_stale"]["status"], "OK")
        self.assertEqual(result_fail["checks"]["head_stale"]["status"], "STALE")

    # --- R14-BSCERR: http_poll_errors criterion --------------------------

    def _status_with_polls(self, recent_polls, endpoint_metrics=None):
        status = self._status(self.now - timedelta(seconds=2), last_header_age_sec=1.0)
        status["http_coverage"] = {"recent_polls": recent_polls}
        if endpoint_metrics is not None:
            status["endpoint_metrics"] = endpoint_metrics
        return status

    def _poll(self, is_error):
        return {"from_block": 1, "to_block": 2, "is_error": is_error}

    def test_http_poll_errors_ok_within_threshold(self):
        """1 failed / 5 rounds = 0.2, not strictly greater than the default
        0.2 threshold -- must stay OK, not WARN, proving the comparison is
        a real '>' and not '>=' silently relabeled."""
        polls = [self._poll(True)] + [self._poll(False)] * 4
        status = self._status_with_polls(polls)
        result = evaluate(status, self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0, reconnect_storm_per_min=10.0)
        self.assertEqual(result["checks"]["http_poll_errors"]["status"], "OK")
        self.assertEqual(result["checks"]["http_poll_errors"]["failed_ratio"], 0.2)
        self.assertNotIn("http_poll_errors", result["reasons"])
        self.assertEqual(result["overall"], "OK")

    def test_http_poll_errors_warn_above_threshold(self):
        """2 failed / 5 rounds = 0.4 > 0.2 threshold -- WARN, and WARN (not
        STALE) is the overall verdict since no heartbeat/head check failed."""
        polls = [self._poll(True), self._poll(True)] + [self._poll(False)] * 3
        status = self._status_with_polls(polls)
        result = evaluate(status, self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0, reconnect_storm_per_min=10.0)
        chk = result["checks"]["http_poll_errors"]
        self.assertEqual(chk["status"], "WARN")
        self.assertEqual(chk["failed_polls"], 2)
        self.assertEqual(chk["total_polls"], 5)
        self.assertAlmostEqual(chk["failed_ratio"], 0.4)
        self.assertIn("http_poll_errors", result["reasons"])
        self.assertEqual(result["overall"], "WARN")

    def test_http_poll_errors_threshold_is_parameterized(self):
        """Same data, different --http-poll-error-ratio -> different verdict:
        proves the threshold is a real parameter, not hardcoded 0.2."""
        polls = [self._poll(True), self._poll(True)] + [self._poll(False)] * 3
        status = self._status_with_polls(polls)
        loose = evaluate(status, self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0,
                          reconnect_storm_per_min=10.0, http_poll_error_ratio=0.5)
        strict = evaluate(status, self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0,
                           reconnect_storm_per_min=10.0, http_poll_error_ratio=0.1)
        self.assertEqual(loose["checks"]["http_poll_errors"]["status"], "OK")
        self.assertEqual(strict["checks"]["http_poll_errors"]["status"], "WARN")

    def test_http_poll_errors_small_n_is_degenerate_and_excluded(self):
        """Only 1 recorded round (even if it failed) is below the default
        3-sample minimum: must be reported DEGENERATE and NOT counted into
        reasons/overall, per the anti-falsification degenerate-denominator
        rule -- a single data point must never silently pass as a clean OK
        nor trigger a WARN off one sample."""
        status = self._status_with_polls([self._poll(True)])
        result = evaluate(status, self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0, reconnect_storm_per_min=10.0)
        chk = result["checks"]["http_poll_errors"]
        self.assertEqual(chk["status"], "DEGENERATE")
        self.assertNotIn("http_poll_errors", result["reasons"])
        self.assertEqual(result["overall"], "OK")

    def test_http_poll_errors_no_polls_recorded_is_unknown(self):
        status = self._status_with_polls([])
        result = evaluate(status, self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0, reconnect_storm_per_min=10.0)
        self.assertEqual(result["checks"]["http_poll_errors"]["status"], "UNKNOWN")
        self.assertNotIn("http_poll_errors", result["reasons"])

    def test_http_poll_errors_missing_http_coverage_is_unknown_not_ok(self):
        """No http_coverage block at all (older status schema) must report
        UNKNOWN, never a silent OK that would hide the absence of data."""
        status = self._status(self.now - timedelta(seconds=2), last_header_age_sec=1.0)
        result = evaluate(status, self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0, reconnect_storm_per_min=10.0)
        self.assertEqual(result["checks"]["http_poll_errors"]["status"], "UNKNOWN")

    def test_http_poll_errors_reports_endpoint_metrics_ratio(self):
        """endpoint_metrics errors/requests is read and folded into the same
        check's detail as a real division, with its numerator/denominator
        both visible (not just an adjective)."""
        polls = [self._poll(False)] * 5
        status = self._status_with_polls(polls, endpoint_metrics={"requests": 60, "errors": 54})
        result = evaluate(status, self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0, reconnect_storm_per_min=10.0)
        chk = result["checks"]["http_poll_errors"]
        self.assertAlmostEqual(chk["endpoint_error_ratio"], 54 / 60)
        self.assertIn("54/60", chk["detail"])

    def test_http_poll_errors_endpoint_metrics_zero_requests_is_degenerate(self):
        """requests=0 is a zero denominator: must say explicitly it cannot be
        converted to a ratio (anti-falsification rule 2), never silently
        show 0.0 or omit the field."""
        polls = [self._poll(False)] * 5
        status = self._status_with_polls(polls, endpoint_metrics={"requests": 0, "errors": 0})
        result = evaluate(status, self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0, reconnect_storm_per_min=10.0)
        chk = result["checks"]["http_poll_errors"]
        self.assertIsNone(chk["endpoint_error_ratio"])
        self.assertIn("无法折算", chk["endpoint_error_ratio_detail"])


class TestMainLoopStuck(unittest.TestCase):
    """
    R15-HBFIX: boundary/behavior tests for the new main_loop_stuck check,
    which reads tools/bsc_forward_capture.py's new watchdog.main_loop block
    (main_loop_phase / main_loop_phase_duration_sec) -- independent of
    heartbeat_stale, since that field is now written by a thread decoupled
    from the main loop it describes.
    """

    def setUp(self):
        self.now = datetime(2026, 9, 25, 12, 0, 0, tzinfo=timezone.utc)

    def _status(self, main_loop_phase, main_loop_phase_duration_sec, heartbeat_age_sec=2.0, last_header_age_sec=3.0):
        return {
            "updated_at_utc": iso(self.now - timedelta(seconds=heartbeat_age_sec)),
            "disk_guard_tripped": False,
            "watchdog": {
                "last_header_age_sec": last_header_age_sec,
                "reconnect_rate_per_min": 0.0,
                "main_loop": {
                    "main_loop_phase": main_loop_phase,
                    "main_loop_phase_duration_sec": main_loop_phase_duration_sec,
                },
            },
        }

    def test_idle_phase_is_ok_regardless_of_duration(self):
        """main_loop_phase == 'idle' means the loop isn't inside any of
        discover/http_poll/backfill right now -- duration is meaningless and
        must never itself trigger STALE."""
        status = self._status("idle", 5000.0)
        result = evaluate(status, self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0, reconnect_storm_per_min=10.0)
        self.assertEqual(result["checks"]["main_loop_stuck"]["status"], "OK")
        self.assertNotIn("main_loop_stuck", result["reasons"])
        self.assertEqual(result["overall"], "OK")

    def test_http_poll_within_threshold_is_ok(self):
        status = self._status("http_poll", 899.9)
        result = evaluate(status, self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0, reconnect_storm_per_min=10.0)
        self.assertEqual(result["checks"]["main_loop_stuck"]["status"], "OK")
        self.assertEqual(result["overall"], "OK")

    def test_http_poll_past_threshold_is_stale_even_with_fresh_heartbeat_and_head(self):
        """The exact scenario R15-HBFIX's new check exists for: heartbeat is
        fresh (written by the independent thread) AND last_header_age_sec is
        fresh (headers still arriving via the WS conn worker threads, which
        don't depend on the main loop at all) -- but the main loop itself has
        been wedged inside http_poll far longer than any real round should
        take. Must be STALE purely from this check, with heartbeat_stale and
        head_stale both still OK."""
        status = self._status("http_poll", 900.1, heartbeat_age_sec=2.0, last_header_age_sec=3.0)
        result = evaluate(status, self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0, reconnect_storm_per_min=10.0)
        self.assertEqual(result["checks"]["main_loop_stuck"]["status"], "STALE")
        self.assertIn("main_loop_stuck", result["reasons"])
        self.assertEqual(result["checks"]["heartbeat_stale"]["status"], "OK")
        self.assertEqual(result["checks"]["head_stale"]["status"], "OK")
        self.assertEqual(result["overall"], "STALE")

    def test_boundary_is_computed_not_hardcoded(self):
        """Flip the threshold and the verdict must flip with it."""
        status = self._status("backfill", 500.0)
        loose = evaluate(status, self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0,
                          reconnect_storm_per_min=10.0, main_loop_stuck_sec=900.0)
        strict = evaluate(status, self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0,
                           reconnect_storm_per_min=10.0, main_loop_stuck_sec=100.0)
        self.assertEqual(loose["checks"]["main_loop_stuck"]["status"], "OK")
        self.assertEqual(strict["checks"]["main_loop_stuck"]["status"], "STALE")

    def test_missing_main_loop_block_is_unknown_not_false_ok(self):
        """Pre-R15-HBFIX status schema (no watchdog.main_loop at all): must
        report UNKNOWN and must NOT be folded into the overall verdict as a
        silent OK."""
        status = {
            "updated_at_utc": iso(self.now - timedelta(seconds=2)),
            "disk_guard_tripped": False,
            "watchdog": {"last_header_age_sec": 1.0, "reconnect_rate_per_min": 0.0},
        }
        result = evaluate(status, self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0, reconnect_storm_per_min=10.0)
        self.assertEqual(result["checks"]["main_loop_stuck"]["status"], "UNKNOWN")
        self.assertNotIn("main_loop_stuck", result["reasons"])
        self.assertEqual(result["overall"], "OK")

    def test_missing_phase_or_duration_fields_is_unknown(self):
        status = self._status("http_poll", 900.1)
        del status["watchdog"]["main_loop"]["main_loop_phase_duration_sec"]
        result = evaluate(status, self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0, reconnect_storm_per_min=10.0)
        self.assertEqual(result["checks"]["main_loop_stuck"]["status"], "UNKNOWN")
        self.assertNotIn("main_loop_stuck", result["reasons"])


class TestHeartbeatStaleBoundary(unittest.TestCase):
    """R15-HBFIX explicit boundary test for heartbeat_stale (complements the
    existing head_stale boundary test above), since since the heartbeat is now
    independently threaded its threshold carries more weight (a stale
    heartbeat is no longer explainable by "the main loop was just busy")."""

    def setUp(self):
        self.now = datetime(2026, 9, 25, 12, 0, 0, tzinfo=timezone.utc)

    def _status(self, heartbeat_age_sec):
        return {
            "updated_at_utc": iso(self.now - timedelta(seconds=heartbeat_age_sec)),
            "disk_guard_tripped": False,
            "watchdog": {"last_header_age_sec": 1.0, "reconnect_rate_per_min": 0.0},
        }

    def test_boundary_is_computed_not_hardcoded(self):
        just_under = evaluate(self._status(179.9), self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0, reconnect_storm_per_min=10.0)
        just_over = evaluate(self._status(180.1), self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0, reconnect_storm_per_min=10.0)
        self.assertEqual(just_under["checks"]["heartbeat_stale"]["status"], "OK")
        self.assertEqual(just_over["checks"]["heartbeat_stale"]["status"], "STALE")
        self.assertEqual(just_under["overall"], "OK")
        self.assertEqual(just_over["overall"], "STALE")


class TestHeadStaleNeverReceivedHeader(unittest.TestCase):
    """
    R15-HBFIX2: smoke-test finding -- a second capture process on the same
    publicnode IP whose WS never received a single header (last_header_age_sec
    stays null forever, since tools/bsc_forward_capture.py only sets
    last_header_at once a real header is decoded) was reported OK by
    head_stale, because that check only judged staleness relative to an
    ALREADY-seen header; "never seen one at all, ever" fell straight through
    the null-check into a blind-spot UNKNOWN that never entered the overall
    verdict's reasons. Fix reads the new status.process_started_at_utc field
    (added alongside this fix in tools/bsc_forward_capture.py,
    ForwardCollector.process_started_at_utc, set from the real wall clock at
    collector construction) and treats "still running with zero headers past
    stale_head_sec" as equivalent evidence of staleness to "head stopped
    advancing".
    """

    def setUp(self):
        self.now = datetime(2026, 9, 25, 14, 0, 0, tzinfo=timezone.utc)

    def _status(self, process_age_sec=None, heartbeat_age_sec=2.0, include_process_started_at=True):
        status = {
            "updated_at_utc": iso(self.now - timedelta(seconds=heartbeat_age_sec)),
            "disk_guard_tripped": False,
            "watchdog": {
                # last_header_age_sec deliberately absent (None) -- this is
                # the exact "never received a header" state.
                "reconnect_rate_per_min": 0.0,
            },
        }
        if include_process_started_at and process_age_sec is not None:
            status["process_started_at_utc"] = iso(self.now - timedelta(seconds=process_age_sec))
        return status

    def test_never_received_header_within_startup_grace_is_ok(self):
        """Process started 119.9s ago (< 120s default stale_head_sec), never
        received a header yet -- still just normal startup, must be OK."""
        status = self._status(process_age_sec=119.9)
        result = evaluate(status, self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0, reconnect_storm_per_min=10.0)
        chk = result["checks"]["head_stale"]
        self.assertEqual(chk["status"], "OK")
        self.assertNotIn("head_stale", result["reasons"])
        self.assertEqual(result["overall"], "OK")

    def test_never_received_header_past_threshold_is_stale(self):
        """Process started 120.1s ago (> 120s default stale_head_sec), STILL
        never received a single header -- this is the smoke-test bug: must be
        STALE with reason 'no_header_since_start', not a silent OK/UNKNOWN."""
        status = self._status(process_age_sec=120.1)
        result = evaluate(status, self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0, reconnect_storm_per_min=10.0)
        chk = result["checks"]["head_stale"]
        self.assertEqual(chk["status"], "STALE")
        self.assertEqual(chk["reason"], "no_header_since_start")
        self.assertAlmostEqual(chk["process_age_sec"], 120.1, places=1)
        self.assertIn("head_stale", result["reasons"])
        self.assertEqual(result["overall"], "STALE")
        self.assertTrue(
            any("no_header_since_start" in a for a in result["suggested_actions"]),
            result["suggested_actions"],
        )

    def test_boundary_is_computed_not_hardcoded(self):
        """Flip stale_head_sec and the verdict must flip with it, on the
        exact same never-received-a-header status payload."""
        status = self._status(process_age_sec=150.0)
        loose = evaluate(status, self.now, stale_heartbeat_sec=180.0, stale_head_sec=200.0, reconnect_storm_per_min=10.0)
        strict = evaluate(status, self.now, stale_heartbeat_sec=180.0, stale_head_sec=100.0, reconnect_storm_per_min=10.0)
        self.assertEqual(loose["checks"]["head_stale"]["status"], "OK")
        self.assertEqual(strict["checks"]["head_stale"]["status"], "STALE")

    def test_missing_process_started_at_utc_is_unknown_not_false_ok(self):
        """Pre-R15-HBFIX2 status schema (no process_started_at_utc at all):
        must stay UNKNOWN, the old behavior -- never silently promoted to OK
        nor to STALE just because the new field happens to be absent."""
        status = self._status(process_age_sec=500.0, include_process_started_at=False)
        result = evaluate(status, self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0, reconnect_storm_per_min=10.0)
        self.assertEqual(result["checks"]["head_stale"]["status"], "UNKNOWN")
        self.assertNotIn("head_stale", result["reasons"])
        self.assertEqual(result["overall"], "OK")

    def test_received_header_before_behavior_is_unchanged(self):
        """Once a header HAS been received (last_header_age_sec is a real
        number), the old last_header_age_sec-vs-stale_head_sec comparison
        governs -- process_started_at_utc is not even consulted, even if it
        would (wrongly) suggest staleness on its own."""
        status = self._status(process_age_sec=99999.0)  # would be STALE if (wrongly) consulted
        status["watchdog"]["last_header_age_sec"] = 3.0  # fresh header
        result = evaluate(status, self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0, reconnect_storm_per_min=10.0)
        chk = result["checks"]["head_stale"]
        self.assertEqual(chk["status"], "OK")
        self.assertEqual(chk["last_header_age_sec"], 3.0)
        self.assertNotIn("process_age_sec", chk)
        self.assertEqual(result["overall"], "OK")

        status["watchdog"]["last_header_age_sec"] = 500.0  # genuinely stale header
        result2 = evaluate(status, self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0, reconnect_storm_per_min=10.0)
        self.assertEqual(result2["checks"]["head_stale"]["status"], "STALE")
        self.assertIn("head_stale", result2["reasons"])
        self.assertNotEqual(result2["checks"]["head_stale"].get("reason"), "no_header_since_start")


class TestMainCli(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    def _run(self, argv):
        # R18-O1: default to nonexistent manifest/state paths under this
        # test's own tmp dir unless the test explicitly overrides them --
        # otherwise these tests would silently fall back to
        # DEFAULT_MANIFEST_FILE/DEFAULT_STATE_FILE (real paths under this
        # repo's data/bsc_forward/), reading/writing real repo state instead
        # of staying hermetic. A nonexistent manifest path is exactly the
        # "no manifest yet" case (UNKNOWN, does not affect overall), so this
        # is a safe, inert default for every test that does not care about
        # the truncated_segments check specifically.
        if "--manifest-file" not in argv:
            argv = argv + ["--manifest-file", str(self.temp_path / "no_manifest.json")]
        if "--state-file" not in argv:
            argv = argv + ["--state-file", str(self.temp_path / "watchdog_state.json")]
        old_argv = sys.argv
        sys.argv = ["bsc_capture_watchdog.py"] + argv
        try:
            return watchdog_main()
        finally:
            sys.argv = old_argv

    def test_missing_status_file_exits_unknown(self):
        missing = self.temp_path / "does_not_exist.json"
        rc = self._run(["--status-file", str(missing), "--json"])
        self.assertEqual(rc, 3)

    def test_healthy_file_exits_zero(self):
        now = datetime.now(timezone.utc)
        status_file = self.temp_path / "status.json"
        status_file.write_text(json.dumps({
            "updated_at_utc": iso(now),
            "disk_guard_tripped": False,
            "watchdog": {"last_header_age_sec": 1.0, "reconnect_rate_per_min": 0.0},
        }))
        rc = self._run(["--status-file", str(status_file), "--json"])
        self.assertEqual(rc, 0)

    def test_stale_file_exits_two(self):
        stale_time = datetime.now(timezone.utc) - timedelta(seconds=999)
        status_file = self.temp_path / "status.json"
        status_file.write_text(json.dumps({
            "updated_at_utc": iso(stale_time),
            "disk_guard_tripped": False,
            "watchdog": {"last_header_age_sec": 999.0, "reconnect_rate_per_min": 0.0},
        }))
        rc = self._run(["--status-file", str(status_file), "--json"])
        self.assertEqual(rc, 2)

    def test_never_writes_to_the_status_file(self):
        """This is a read-only tool: it must not modify the status file it reads."""
        now = datetime.now(timezone.utc)
        status_file = self.temp_path / "status.json"
        payload = {
            "updated_at_utc": iso(now),
            "disk_guard_tripped": False,
            "watchdog": {"last_header_age_sec": 1.0, "reconnect_rate_per_min": 0.0},
        }
        status_file.write_text(json.dumps(payload))
        before_mtime = status_file.stat().st_mtime_ns
        before_bytes = status_file.read_bytes()
        self._run(["--status-file", str(status_file), "--json"])
        self.assertEqual(status_file.stat().st_mtime_ns, before_mtime)
        self.assertEqual(status_file.read_bytes(), before_bytes)


class TestTruncatedSegmentsIncreased(unittest.TestCase):
    """
    R18-O1 (Q1 review): tools/bsc_forward_capture.py's SegmentManager records
    a hard-kill-recovered, gzip-incomplete segment under manifest.json's
    truncated_segments list instead of sealed_segments. Nothing previously
    polled that list -- these tests cover the watchdog check that does.
    """

    def setUp(self):
        self.now = datetime(2026, 9, 27, 12, 0, 0, tzinfo=timezone.utc)

    def _status(self):
        return {
            "updated_at_utc": iso(self.now),
            "disk_guard_tripped": False,
            "watchdog": {"last_header_age_sec": 1.0, "reconnect_rate_per_min": 0.0},
        }

    # --- evaluate() pure-function behavior -------------------------------

    def test_no_manifest_data_is_unknown_and_does_not_affect_overall(self):
        result = evaluate(
            self._status(), self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0,
            reconnect_storm_per_min=10.0,
            truncated_segments_count=None, last_seen_truncated_segments_count=None,
        )
        self.assertEqual(result["checks"]["truncated_segments"]["status"], "UNKNOWN")
        self.assertEqual(result["overall"], "OK")
        self.assertNotIn("truncated_segments_increased", result["reasons"])

    def test_first_run_establishes_baseline_without_warning(self):
        """No state file yet (last_seen=None): even a nonzero count on the
        very first run is a baseline, not a fresh WARN -- see evaluate()'s
        docstring for why main() persists it as the baseline right after."""
        result = evaluate(
            self._status(), self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0,
            reconnect_storm_per_min=10.0,
            truncated_segments_count=3, last_seen_truncated_segments_count=None,
        )
        chk = result["checks"]["truncated_segments"]
        self.assertEqual(chk["status"], "OK")
        self.assertEqual(chk["truncated_segments_count"], 3)
        self.assertEqual(result["overall"], "OK")

    def test_count_increased_warns(self):
        result = evaluate(
            self._status(), self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0,
            reconnect_storm_per_min=10.0,
            truncated_segments_count=2, last_seen_truncated_segments_count=1,
        )
        chk = result["checks"]["truncated_segments"]
        self.assertEqual(chk["status"], "WARN")
        self.assertIn("truncated_segments_increased", result["reasons"])
        self.assertEqual(result["overall"], "WARN")

    def test_count_unchanged_is_ok(self):
        result = evaluate(
            self._status(), self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0,
            reconnect_storm_per_min=10.0,
            truncated_segments_count=2, last_seen_truncated_segments_count=2,
        )
        self.assertEqual(result["checks"]["truncated_segments"]["status"], "OK")
        self.assertEqual(result["overall"], "OK")

    def test_count_decreased_is_ok_not_warn(self):
        """A decrease (e.g. an operator archived/cleaned up old truncated
        segments) is not itself alarming -- only a NEW truncation (an
        increase) is."""
        result = evaluate(
            self._status(), self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0,
            reconnect_storm_per_min=10.0,
            truncated_segments_count=1, last_seen_truncated_segments_count=5,
        )
        self.assertEqual(result["checks"]["truncated_segments"]["status"], "OK")
        self.assertEqual(result["overall"], "OK")

    def test_increase_warn_does_not_escalate_to_stale(self):
        """truncated_segments_increased is a WARN-class reason, like
        disk_guard_tripped/reconnect_storm -- it must not push overall to
        STALE on its own."""
        result = evaluate(
            self._status(), self.now, stale_heartbeat_sec=180.0, stale_head_sec=120.0,
            reconnect_storm_per_min=10.0,
            truncated_segments_count=9, last_seen_truncated_segments_count=1,
        )
        self.assertEqual(result["overall"], "WARN")

    # --- load_truncated_segment_count() / state file I/O ------------------

    def test_load_truncated_segment_count_missing_file_is_none(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(load_truncated_segment_count(Path(d) / "manifest.json"))

    def test_load_truncated_segment_count_reads_real_manifest(self):
        with tempfile.TemporaryDirectory() as d:
            manifest_file = Path(d) / "manifest.json"
            manifest_file.write_text(json.dumps({
                "sealed_segments": [{"filename": "a.sealed"}],
                "truncated_segments": [
                    {"filename": "b.sealed.truncated"},
                    {"filename": "c.sealed.truncated"},
                ],
            }))
            self.assertEqual(load_truncated_segment_count(manifest_file), 2)

    def test_load_truncated_segment_count_missing_key_is_zero(self):
        with tempfile.TemporaryDirectory() as d:
            manifest_file = Path(d) / "manifest.json"
            manifest_file.write_text(json.dumps({"sealed_segments": []}))
            self.assertEqual(load_truncated_segment_count(manifest_file), 0)

    def test_load_truncated_segment_count_corrupt_json_is_none(self):
        with tempfile.TemporaryDirectory() as d:
            manifest_file = Path(d) / "manifest.json"
            manifest_file.write_text("{not valid json")
            self.assertIsNone(load_truncated_segment_count(manifest_file))

    def test_state_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            state_file = Path(d) / "sub" / "state.json"  # parent dir does not exist yet
            self.assertEqual(load_watchdog_state(state_file), {})
            save_watchdog_state_atomic(state_file, {"last_truncated_segments_count": 4})
            self.assertEqual(load_watchdog_state(state_file)["last_truncated_segments_count"], 4)

    # --- end-to-end via main() CLI ----------------------------------------

    def test_cli_second_run_warns_and_exits_one_after_increase(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            status_file = tmp / "status.json"
            status_file.write_text(json.dumps(self._status()))
            manifest_file = tmp / "manifest.json"
            state_file = tmp / "state.json"

            def run():
                old_argv = sys.argv
                sys.argv = [
                    "bsc_capture_watchdog.py",
                    "--status-file", str(status_file),
                    "--manifest-file", str(manifest_file),
                    "--state-file", str(state_file),
                    "--json",
                    # Q1 review (ported to main): this test's fixture status
                    # file is timestamped at the CLASS's hardcoded self.now
                    # (see setUp), not the real wall clock -- without --now,
                    # main() compares that fixed timestamp against
                    # datetime.now(timezone.utc) and this test starts failing
                    # the moment real time drifts more than
                    # stale_heartbeat_sec past self.now. Pinning --now to the
                    # same fixture instant makes this test's own pass/fail
                    # independent of when it happens to run.
                    "--now", iso(self.now),
                ]
                try:
                    return watchdog_main()
                finally:
                    sys.argv = old_argv

            # Run 1: 1 truncated segment, no state file yet -> baseline, OK.
            manifest_file.write_text(json.dumps({"truncated_segments": [{"filename": "a.sealed.truncated"}]}))
            rc1 = run()
            self.assertEqual(rc1, 0)
            self.assertTrue(state_file.exists())
            self.assertEqual(json.loads(state_file.read_text())["last_truncated_segments_count"], 1)

            # Run 2: a second truncated segment appears -> WARN, exit 1.
            manifest_file.write_text(json.dumps({
                "truncated_segments": [
                    {"filename": "a.sealed.truncated"},
                    {"filename": "b.sealed.truncated"},
                ]
            }))
            rc2 = run()
            self.assertEqual(rc2, 1)
            self.assertEqual(json.loads(state_file.read_text())["last_truncated_segments_count"], 2)

            # Run 3: unchanged at 2 -> back to OK (not a re-alert every tick).
            rc3 = run()
            self.assertEqual(rc3, 0)


if __name__ == "__main__":
    unittest.main()
