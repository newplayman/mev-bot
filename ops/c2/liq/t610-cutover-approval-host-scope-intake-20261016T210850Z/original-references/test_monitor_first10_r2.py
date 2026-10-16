import json
import os
import pathlib
import tempfile
import unittest
from datetime import datetime, timezone

import monitor_first10_r2 as m


HERE = pathlib.Path(__file__).parent
FIXTURE = HERE / "fixtures/t570-real-nodestate-samples.jsonl"


def fresh_state():
    return {"paused_since_mono_ns": None, "paused_elapsed_s": None,
            "last_node_pause_s": None, "last_event_mono_ns": None,
            "node_pause_state": "UNKNOWN", "rollup_node_paused": None}


class MonitorR2Tests(unittest.TestCase):
    def test_real_event_schema_and_monotonic_pause_accumulation(self):
        pause, recovery = [json.loads(x) for x in FIXTURE.read_text().splitlines()]
        state = fresh_state()
        pause.update({"head_recv_mono_ns": 1_000_000_000,
                      "end_mono_ns": 2_000_000_000})
        alerts, stops = m.parse_event(pause, state, 2_000_000_000)
        self.assertEqual(alerts, [])
        self.assertEqual(stops, [])
        self.assertEqual(state["node_pause_state"], "PAUSED")
        # Recovery duration uses monotonic event stamps, not head receive times.
        recovery.update({"head_recv_mono_ns": 1_500_000_000,
                         "end_mono_ns": 60_000_000_000})
        alerts, stops = m.parse_event(recovery, state, 60_000_000_000)
        self.assertNotIn("node_pause_gt60s_before_recovery", stops)
        self.assertEqual(state["node_pause_state"], "RECOVERED_OR_NOT_PAUSED")
        self.assertIsNone(state["paused_since_mono_ns"])

    def test_pause_over_60s_stops_even_when_new_heads_arrive(self):
        pause, recovery = [json.loads(x) for x in FIXTURE.read_text().splitlines()]
        state = fresh_state()
        pause.update({"head_recv_mono_ns": 1_000_000_000,
                      "end_mono_ns": 2_000_000_000})
        m.parse_event(pause, state, 2_000_000_000)
        recovery.update({"head_recv_mono_ns": 62_000_000_000,
                         "end_mono_ns": 63_000_000_000})
        _, stops = m.parse_event(recovery, state, 63_000_000_000)
        self.assertIn("node_pause_gt60s_before_recovery", stops)

    def test_unknown_continuity_event_does_not_clear_pause_timer(self):
        pause, _ = [json.loads(x) for x in FIXTURE.read_text().splitlines()]
        state = fresh_state()
        pause["end_mono_ns"] = 10_000_000_000
        m.parse_event(pause, state, 10_000_000_000)
        gap = dict(pause, reason="newheads_discontinuity_gap",
                   outcome="NODESTATE_UNKNOWN", end_mono_ns=40_000_000_000)
        alerts, stops = m.parse_event(gap, state, 40_000_000_000)
        self.assertIn("UNKNOWN:pause_recovery_not_confirmed_pre_health_gate", alerts)
        self.assertEqual(stops, [])
        self.assertEqual(state["paused_since_mono_ns"], 10_000_000_000)

    def test_rollup_paused_state_drives_monotonic_timer_and_recovery(self):
        state = fresh_state()
        paused = {"submit_attempts": 0, "broadcast_count": 0,
                  "node_paused": True, "node_lag_s": 45,
                  "order_mono_ns": 1_000_000_000}
        alerts = m.apply_rollup_state(paused, state, 1_000_000_000)
        self.assertIn("UNKNOWN:rollup_pause_onset_not_observed", alerts)
        self.assertEqual(state["paused_since_mono_ns"], 1_000_000_000)
        recovered = dict(paused, node_paused=False)
        recovered["order_mono_ns"] = 62_000_000_000
        m.apply_rollup_state(recovered, state, 62_000_000_000)
        self.assertEqual(state["last_node_pause_s"], 61.0)
        self.assertTrue(state["rollup_pause_exceeded_60s"])
        self.assertIsNone(state["paused_since_mono_ns"])

    def test_ports_are_checked_independently_when_one_sample_is_unknown(self):
        state = {"slope_latched": False, "load_streak": 0}
        sample = {"rss_mib": 100.0, "load1": 0.1,
                  "connections_9642": None, "connections_8548": 2}
        reasons = m.evaluate_sample(state, sample, None)
        self.assertIn("UNKNOWN:connections_9642", reasons)
        self.assertIn("connections_8548_gt1", reasons)

    def test_old_paused_rollup_is_ordered_before_healthy_event_and_bad_time_is_unknown(self):
        wall_offset = __import__("time").time_ns() - __import__("time").monotonic_ns()
        old_wall_ns = int(datetime(2026, 10, 16, 19, 0, tzinfo=timezone.utc).timestamp() * 1e9)
        new_wall_ns = old_wall_ns + 1_000_000_000
        old_mono = old_wall_ns - wall_offset
        new_mono = new_wall_ns - wall_offset
        pause_rollup = {"window_end": "2026-10-16T19:00:00Z",
                        "totals": {"submit_attempts": 0, "broadcast_count": 0},
                        "node": {"paused": True, "lag_s": 45}}
        healthy = json.loads(FIXTURE.read_text().splitlines()[1])
        healthy.update({"reason": "no_dirty_universe_pool_in_receipts",
                        "outcome": "NODESTATE_FAIL_CLOSED_PRE_SIGN",
                        "end_mono_ns": new_mono})
        ordered, unordered, unordered_rollups, alerts = m.order_state_observations([healthy], [pause_rollup])
        self.assertEqual(unordered, [])
        self.assertEqual(unordered_rollups, [])
        self.assertEqual(alerts, [])
        self.assertEqual([item[2] for item in ordered], ["rollup", "event"])
        state = fresh_state()
        for _, _, kind, item in ordered:
            if kind == "rollup":
                m.apply_rollup_state(item, state, new_mono)
            else:
                event_alerts, _ = m.parse_event(item, state, new_mono)
                self.assertEqual(event_alerts, [])
        self.assertIsNone(state["paused_since_mono_ns"])
        self.assertEqual(state["node_pause_state"], "RECOVERED_OR_NOT_PAUSED")
        bad = dict(pause_rollup, window_end="unknown")
        _, _, bad_rollups, bad_alerts = m.order_state_observations([], [bad])
        self.assertEqual(bad_alerts, ["UNKNOWN:rollup_order:RuntimeError"])
        self.assertEqual(bad_rollups, [{"submit_attempts": 0, "broadcast_count": 0}])
        untouched = fresh_state()
        self.assertIsNone(untouched["paused_since_mono_ns"])
        bad["totals"] = {"submit_attempts": 1, "broadcast_count": 0}
        _, _, submit_rollups, _ = m.order_state_observations([], [bad])
        self.assertEqual(submit_rollups[0]["submit_attempts"], 1)

    def test_submit_stop_is_latched_across_failed_host_sample_iteration(self):
        state = set()
        first = m.latch_stop_reasons(state, ["submit_attempts_nonzero"])
        second = m.latch_stop_reasons(state, [])
        self.assertEqual(first, ["submit_attempts_nonzero"])
        self.assertEqual(second, ["submit_attempts_nonzero"])
        sample = {"rss_mib": 500.0, "load1": None,
                  "connections_9642": None, "connections_8548": None}
        reasons = m.evaluate_sample({"slope_latched": False, "load_streak": 0}, sample, None)
        reasons.extend(second)
        actionable = [reason for reason in reasons if not reason.startswith("UNKNOWN:")]
        self.assertIn("submit_attempts_nonzero", actionable)
        expected = {"pid": 410, "exe": "/new-base/bin/g2-live-shadow",
                    "start_ticks": "9001", "workdir": "/new-base/runs/one"}
        signalled = []
        self.assertTrue(m.guarded_term(expected, dict(expected),
                                       lambda pid, sig: signalled.append((pid, sig))))
        self.assertEqual(len(signalled), 1)

    def test_slope_latch_survives_first_report_and_800mib_requires_guard(self):
        state = {"slope_latched": False, "load_streak": 0}
        first = {"rss_mib": 799.0, "load1": 0.1,
                 "connections_9642": 1, "connections_8548": 1}
        self.assertEqual(m.evaluate_sample(state, first, 1.01), [])
        second = dict(first, rss_mib=800.0)
        self.assertIn("latched_slope_gt1_and_rss_ge800",
                      m.evaluate_sample(state, second, 0.1))
        self.assertTrue(state["slope_latched"])

    def test_identity_mismatch_never_sends_term_even_when_threshold_hit(self):
        expected = {"pid": 410, "exe": "/new-base/bin/g2-live-shadow",
                    "start_ticks": "9001", "workdir": "/new-base/runs/one"}
        reused = dict(expected, start_ticks="9002")
        sent = []
        self.assertFalse(m.guarded_term(expected, reused,
                                        lambda pid, sig: sent.append((pid, sig))))
        self.assertEqual(sent, [])

    def test_600s_main_loop_report_is_one_shot_and_monitor_continues_until_run_end(self):
        state = {"first_report_done": False, "slope_latched": True}
        emit, keep = m.report_due(600, True, state)
        self.assertTrue(emit)
        self.assertTrue(keep)
        self.assertTrue(state["slope_latched"])
        emit, keep = m.report_due(620, True, state)
        self.assertFalse(emit)
        self.assertTrue(keep)
        emit, keep = m.report_due(640, False, state)
        self.assertFalse(emit)
        self.assertFalse(keep)

    def test_finalization_short_window_captures_delayed_permanent_stop_flag(self):
        root = pathlib.Path(tempfile.mkdtemp(prefix="t597-r2-finalize-"))
        workdir = root / "runs" / "run-one"
        logs = root / "logs"
        workdir.mkdir(parents=True)
        logs.mkdir()
        flag = root / "PERMANENT_STOP.flag"
        summary = {"exit_reason": "permanent_stop:test", "submit_attempts": 0,
                   "broadcast_count": 0,
                   "nodestate": {"nodews": {"permanent_stop": True}}}
        (workdir / "summary.json").write_text(json.dumps(summary))
        (logs / "run-one.out").write_text("LIVE_SHADOW_SUMMARY " + json.dumps(summary) + "\n")
        (logs / "run-one.err").write_text("")
        clock = {"now": 0.0}
        def monotonic():
            current = clock["now"]
            clock["now"] += 0.2
            return current
        sleep_calls = []
        def fake_sleep(_seconds):
            sleep_calls.append(_seconds)
            flag.write_text("rc=4\n")
        output = root / "monitor.jsonl"
        fd = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        old_base = m.BASE
        try:
            m.BASE = root
            m.finalize_after_exit(workdir, "run-one", fd, 1.0, flag,
                                  monotonic_fn=monotonic, sleep_fn=fake_sleep)
        finally:
            m.BASE = old_base
            os.close(fd)
        row = json.loads(output.read_text().splitlines()[0])
        self.assertTrue(row["permanent_stop_flag"])
        self.assertEqual(row["summary_file"]["submit_attempts"], 0)
        self.assertEqual(row["summary_stdout"]["broadcast_count"], 0)
        self.assertEqual(row["alerts"], [])
        self.assertTrue(sleep_calls)

    def test_unknown_required_fields_are_alerts_not_pass(self):
        alerts, stops = m.parse_event({"path": "nodestate", "outcome": "NODESTATE_UNKNOWN"}, fresh_state(), 0)
        self.assertTrue(alerts)
        self.assertEqual(stops, [])
        with self.assertRaisesRegex(RuntimeError, "UNKNOWN:rollup_required_fields"):
            m.parse_rollup_object({"totals": {"submit_attempts": 0}, "node": {"paused": "false"}})

    def test_monitor_uses_fixed_incremental_inputs_not_rglob(self):
        source = (HERE / "monitor_first10_r2.py").read_text()
        self.assertNotIn("rglob(", source)
        self.assertIn('"nodestate-events.jsonl"', source)
        self.assertIn('"rollup.jsonl"', source)
        self.assertIn('"summary.json"', source)


if __name__ == "__main__":
    unittest.main()
