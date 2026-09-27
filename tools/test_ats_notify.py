#!/usr/bin/env python3
"""
Unit tests for tools/ats_notify.py (R18-O1 OnFailure notifier).
Zero-network, zero-real-subprocess: systemctl/ATS_NOTIFY_CMD invocations are
injected via the `runner` parameter instead of touching the real system.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.ats_notify import (
    get_status_tail,
    format_alert,
    append_alert,
    run_notify_cmd,
    main as notify_main,
)


def fake_runner(stdout="", stderr="", returncode=0):
    def _runner(*args, **kwargs):
        return SimpleNamespace(stdout=stdout, stderr=stderr, returncode=returncode)
    return _runner


def raising_runner(exc):
    def _runner(*args, **kwargs):
        raise exc
    return _runner


class TestAtsNotify(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.alerts_log = Path(self._tmp.name) / "r14_artifacts" / "alerts.log"

    # 1. Happy path: status tail is captured and truncated to the last N lines.
    def test_get_status_tail_truncates_to_last_lines(self):
        many_lines = "\n".join(f"line{i}" for i in range(100))
        tail = get_status_tail("ats-capture.service", lines=5, runner=fake_runner(stdout=many_lines))
        lines = tail.splitlines()
        self.assertEqual(len(lines), 5)
        self.assertEqual(lines[-1], "line99")

    # 2. systemctl invocation failing (missing binary, etc.) never raises.
    def test_get_status_tail_never_raises_on_subprocess_failure(self):
        tail = get_status_tail("ats-capture.service", runner=raising_runner(FileNotFoundError("no systemctl")))
        self.assertIn("failed to run systemctl", tail)

    # 3. format_alert always includes the unit name and a timestamp header.
    def test_format_alert_includes_unit_and_timestamp(self):
        alert = format_alert("bsc-capture.service", "Active: failed")
        self.assertIn("unit=bsc-capture.service", alert)
        self.assertIn("Active: failed", alert)
        self.assertTrue(alert.startswith("["))

    # 4. append_alert creates parent dirs and appends (never truncates).
    def test_append_alert_creates_dirs_and_appends(self):
        append_alert(self.alerts_log, "first\n")
        append_alert(self.alerts_log, "second\n")
        content = self.alerts_log.read_text()
        self.assertIn("first", content)
        self.assertIn("second", content)
        self.assertEqual(content, "first\nsecond\n")

    # 5. ATS_NOTIFY_CMD unset -> run_notify_cmd is a no-op returning None.
    def test_run_notify_cmd_noop_when_unset(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ATS_NOTIFY_CMD", None)
            rc = run_notify_cmd("ats-capture.service", self.alerts_log, runner=fake_runner())
            self.assertIsNone(rc)

    # 6. ATS_NOTIFY_CMD set -> invoked with unit/alerts-log in its env.
    def test_run_notify_cmd_invokes_with_env(self):
        captured = {}

        def capturing_runner(cmd, shell=None, env=None, timeout=None):
            captured["cmd"] = cmd
            captured["env"] = env
            return SimpleNamespace(returncode=0)

        with mock.patch.dict(os.environ, {"ATS_NOTIFY_CMD": "echo hi"}):
            rc = run_notify_cmd("ats-panel.service", self.alerts_log, runner=capturing_runner)
        self.assertEqual(rc, 0)
        self.assertEqual(captured["cmd"], "echo hi")
        self.assertEqual(captured["env"]["ATS_NOTIFY_UNIT"], "ats-panel.service")
        self.assertEqual(captured["env"]["ATS_NOTIFY_ALERTS_LOG"], str(self.alerts_log))

    # 7. ATS_NOTIFY_CMD raising never propagates.
    def test_run_notify_cmd_never_raises(self):
        with mock.patch.dict(os.environ, {"ATS_NOTIFY_CMD": "boom"}):
            rc = run_notify_cmd(
                "ats-capture.service", self.alerts_log, runner=raising_runner(TimeoutError("timed out"))
            )
        self.assertIsNone(rc)

    # 8. main() always exits 0 (best-effort notifier), and writes the log.
    def test_main_writes_log_and_exits_zero(self):
        with mock.patch("tools.ats_notify.subprocess.run", fake_runner(stdout="Active: failed")):
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("ATS_NOTIFY_CMD", None)
                rc = notify_main(["--unit", "rh-radar-hourly.service", "--alerts-log", str(self.alerts_log)])
        self.assertEqual(rc, 0)
        content = self.alerts_log.read_text()
        self.assertIn("unit=rh-radar-hourly.service", content)

    # 9. main() still exits 0 even if the alerts.log path is unwritable.
    def test_main_exits_zero_even_if_alerts_log_unwritable(self):
        # Point alerts_log at a path whose parent cannot be created (a file
        # standing where a directory is needed).
        blocker = Path(self._tmp.name) / "blocker_file"
        blocker.write_text("not a directory")
        bad_log = blocker / "alerts.log"

        with mock.patch("tools.ats_notify.subprocess.run", fake_runner(stdout="")):
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("ATS_NOTIFY_CMD", None)
                rc = notify_main(["--unit", "ats-capture.service", "--alerts-log", str(bad_log)])
        self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
