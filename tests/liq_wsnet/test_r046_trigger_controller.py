import importlib.util
import signal
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "ops/t2/liq/T001/R046-trigger-controller.py"
spec = importlib.util.spec_from_file_location("r046_controller", MODULE_PATH)
controller = importlib.util.module_from_spec(spec)
spec.loader.exec_module(controller)
watch_path = ROOT / "ops/t2/liq/T001/R046-trigger-root-watch.py"
watch_spec = importlib.util.spec_from_file_location("r046_root_watch", watch_path)
root_watch = importlib.util.module_from_spec(watch_spec)
watch_spec.loader.exec_module(root_watch)


class ControllerLifecycleTests(unittest.TestCase):
    def lifecycle(self, **overrides):
        events=[]; stop=threading.Event(); child={"alive":False,"exit_code":None}
        values={
            "stop_requested":stop.is_set,
            "mark_pause":lambda:events.append("mark_pause"),
            "pause_recorder":lambda:events.append("pause"),
            "wait_recorder_stopped":lambda:True,
            "recorder_is_stopped":lambda:True,
            "launch_child":lambda:events.append("launch") or child,
            "supervise_child":lambda c:{"child_exit_code":0,"child_fully_exited":True,"campaign":{"status":"PASS"}},
            "child_is_stopped":lambda c:not c["alive"],
            "stop_child":lambda c:events.append("stop_child"),
            "lock_free_now":lambda:True,
            "no_feed_connections":lambda:True,
            "reconcile":lambda:events.append("reconcile") or {"status":"PASS"},
            "resume":lambda:events.append("resume") or {"resumed":True},
        }
        values.update(overrides)
        state=controller.controller_lifecycle(**values)
        return state,events,stop,child

    def test_failed_preflight_never_calls_pause(self):
        called=[]
        allowed=controller.preflight_allows_pause({"status":"BLOCKED","ready":False,"checks":{"preflight":{"checks":{"pass":False}}}})
        if allowed: called.append("pause")
        self.assertFalse(allowed); self.assertEqual(called,[])

    def test_market_carry_must_hash_bind_the_completed_immediate_journal(self):
        import hashlib, json
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); prior=root/"journal-r046-triggered.jsonl"; source=root/"combined.jsonl"
            row={"task_run_id":"r046-immediate-20261011T140000Z","nonce":7,"status":"SETTLED"}
            raw=(json.dumps(row,sort_keys=True)+"\n").encode()
            prior.write_bytes(raw); source.write_bytes(raw)
            ledger=root/"budget-ledger.json"
            ledger.write_text(json.dumps({"source_journal":{"path":str(source),
                "sha256":hashlib.sha256(raw).hexdigest()}}))
            self.assertTrue(controller.carry_includes_completed_batch(ledger,prior))
            source.write_text("{}\n")
            self.assertFalse(controller.carry_includes_completed_batch(ledger,prior))

    def test_market_window_uses_exclusive_feed_slot_without_pausing_or_resuming_recorder(self):
        state,events,_,_=self.lifecycle(pause_required=False)
        self.assertEqual(state["phase"],"CHILD_EXITED")
        self.assertEqual(state["recorder_state"],"NOT_EXPECTED")
        self.assertEqual(events.count("launch"),1)
        self.assertEqual(events.count("reconcile"),1)
        self.assertNotIn("mark_pause",events); self.assertNotIn("pause",events); self.assertNotIn("resume",events)
        self.assertEqual(controller.overall_verdict(state),"COMPLETE")

    def test_market_window_refuses_existing_feed_or_held_lock_before_child_launch(self):
        for lock_free, no_feeds in ((False,True),(True,False)):
            events=[]
            state,_,_,_=self.lifecycle(pause_required=False,
                lock_free_now=lambda:lock_free,
                no_feed_connections=lambda:no_feeds,
                launch_child=lambda:events.append("launch"))
            self.assertEqual(state["phase"],"BLOCKED_FEED_SLOT_NOT_EXCLUSIVE")
            self.assertNotIn("launch",events)
            self.assertEqual(controller.overall_verdict(state),"BLOCKED_RECOVERY_REQUIRED")

    def test_immediate_batch_waits_for_child_group_and_feed_slot_before_single_restore(self):
        recorder={"alive":True}; child={"alive":True,"descendant":True}; slot={"free":False}
        events=[]
        def pause(): events.append("pause"); recorder["alive"]=False
        def wait_old(): return not recorder["alive"]
        def supervise(_child):
            child.update(alive=False,descendant=False); slot["free"]=True
            return {"child_exit_code":0,"child_fully_exited":True,
                    "campaign":{"status":"PASS"}}
        def child_stopped(_child): return not child["alive"] and not child["descendant"]
        def restore():
            assert child_stopped(child) and slot["free"] and recorder["alive"] is False
            events.append("restore"); recorder["alive"]=True
            return {"resumed":True,"deadline":"unchanged"}
        state,_,_,_=self.lifecycle(pause_recorder=pause,wait_recorder_stopped=wait_old,
            recorder_is_stopped=wait_old,launch_child=lambda:child,supervise_child=supervise,
            child_is_stopped=child_stopped,lock_free_now=lambda:slot["free"],
            no_feed_connections=lambda:slot["free"],resume=restore,
            reconcile=lambda:events.append("reconcile") or {"status":"PASS"})
        self.assertEqual(events,["pause","reconcile","restore"])
        self.assertEqual(state["resume"]["deadline"],"unchanged")
        self.assertEqual(events.count("restore"),1)
        self.assertTrue(recorder["alive"])

    def test_signal_before_pause_performs_no_pause_or_resume(self):
        events=[]; stop=threading.Event(); stop.set()
        state,_,_,_=self.lifecycle(stop_requested=stop.is_set,
            mark_pause=lambda:events.append("mark_pause"),pause_recorder=lambda:events.append("pause"),
            resume=lambda:events.append("resume") or {"resumed":True})
        self.assertEqual(state["phase"],"INTERRUPTED_BEFORE_PAUSE")
        self.assertEqual(events,[]); self.assertFalse(state["pause_attempted"])

    def test_sigint_during_pause_stops_before_launch_then_reconciles_and_resumes_once(self):
        events=[]; stop=threading.Event()
        def pause(): events.append("pause")
        def wait(): stop.set(); return True
        state,_,_,_=self.lifecycle(stop_requested=stop.is_set,pause_recorder=pause,
            wait_recorder_stopped=wait,recorder_is_stopped=lambda:True,
            mark_pause=lambda:events.append("mark_pause"),
            launch_child=lambda:events.append("launch"),
            reconcile=lambda:events.append("reconcile") or {"status":"UNKNOWN"},
            resume=lambda:events.append("resume") or {"resumed":True})
        self.assertEqual(state["phase"],"INTERRUPTED_BEFORE_LAUNCH")
        self.assertNotIn("launch",events); self.assertEqual(events.count("resume"),1)
        self.assertEqual(state["reconciliation"]["status"],"UNKNOWN")

    def test_sigterm_after_pause_before_popen_restores_once_without_live_launch(self):
        events=[]; stop=threading.Event()
        state,_,_,_=self.lifecycle(stop_requested=stop.is_set,
            wait_recorder_stopped=lambda:(stop.set() or True),
            mark_pause=lambda:events.append("mark_pause"),pause_recorder=lambda:events.append("pause"),
            launch_child=lambda:events.append("launch"),
            resume=lambda:events.append("resume") or {"resumed":True})
        self.assertEqual(state["phase"],"INTERRUPTED_BEFORE_LAUNCH")
        self.assertNotIn("launch",events); self.assertEqual(events.count("resume"),1)

    def test_child_alive_or_lock_held_never_resumes(self):
        events=[]; child={"alive":True}
        state,_,_,_=self.lifecycle(launch_child=lambda:child,
            supervise_child=lambda c:{"child_exit_code":None,"child_fully_exited":False,"stop_reason":"SIGNAL_STOP"},
            child_is_stopped=lambda c:not c["alive"],stop_child=lambda c:events.append("graceful_signal"),
            lock_free_now=lambda:False,no_feed_connections=lambda:False,
            resume=lambda:events.append("resume") or {"resumed":True})
        self.assertFalse(state["child_fully_exited"]); self.assertFalse(state["lock_free"])
        self.assertNotIn("resume",events); self.assertEqual(state["phase"],"BLOCKED_RECOVERY_REQUIRED")

    def test_supervisor_outer_timeout_includes_grace_window(self):
        child=type("Child",(),{"pid":424242,"poll":lambda self:None})()
        now=[0.0]; sent=[]
        original_kill,original_group=controller.os.killpg,controller._process_group_alive
        try:
            controller.os.killpg=lambda pid,sig:sent.append((now[0],sig))
            controller._process_group_alive=lambda pid:False
            result=controller._supervise_child(child,stop_requested=lambda:False,unknown_journal=lambda:False,
                timeout_seconds=660,graceful_seconds=20,sleep=lambda delay:now.__setitem__(0,now[0]+delay),clock=lambda:now[0])
        finally: controller.os.killpg,controller._process_group_alive=original_kill,original_group
        self.assertEqual(result["stop_reason"],"OUTER_TIMEOUT")
        self.assertLessEqual(now[0],660.001)
        self.assertEqual(len(sent),1)

    def test_exit_two_and_coverage_unknown_cannot_be_complete_when_account_is_flat(self):
        rows=[]
        for i in range(50):
            h="0x"+format(i+1,"064x")
            rows.append({"route":"rh_official" if i<25 else "blockrazor_us","nonce":i,
                "trigger_ref":"feed_message_seq","frame_ordinal":i+1,"tx_ordinal":0,
                "trigger_hash":h,"tx_hash":"0x"+format(i+100,"064x"),
                "trigger_selector_proof":{"classification":"router_selector_proxy_not_receipt_swap"},
                "k":0,"trigger_block_n":100,"own_block_n_plus_k":100,"own_transaction_index":i})
        campaign=controller.campaign_verdict(2,{"results":rows},0,ROOT)
        state={"pause_attempted":True,"recorder_stopped":True,"child_fully_exited":True,
               "lock_free":True,"feed_connection_n":0,"campaign":campaign,"child_exit_code":2,
               "reconciliation":{"status":"PASS","balance_delta_wei":"0"},"resume":{"resumed":True}}
        self.assertEqual(campaign["coverage"]["coverage_status"],"UNKNOWN")
        self.assertEqual(controller.overall_verdict(state),"UNKNOWN")

    def test_lifecycle_exit_two_unknown_coverage_and_flat_balance_stays_unknown(self):
        rows=[]
        for i in range(50):
            h="0x"+format(i+1,"064x")
            rows.append({"route":"rh_official" if i<25 else "blockrazor_us","nonce":i,
                "trigger_ref":"feed_message_seq","frame_ordinal":i+1,"tx_ordinal":0,
                "trigger_hash":h,"tx_hash":"0x"+format(i+100,"064x"),
                "trigger_selector_proof":{"classification":"router_selector_proxy_not_receipt_swap"},
                "k":0,"trigger_block_n":100,"own_block_n_plus_k":100,"own_transaction_index":i})
        campaign=controller.campaign_verdict(2,{"results":rows},0,ROOT)
        state,events,_,_=self.lifecycle(
            supervise_child=lambda child:{"child_exit_code":2,"child_fully_exited":True,
                "stop_reason":"UNKNOWN_STOP","campaign":campaign},
            reconcile=lambda:{"status":"PASS","balance_delta_wei":"0"},
            resume=lambda:{"resumed":True})
        self.assertEqual(campaign["coverage"]["coverage_status"],"UNKNOWN")
        self.assertEqual(controller.overall_verdict(state),"UNKNOWN")
        self.assertEqual(state["reconciliation"]["status"],"PASS")
        self.assertEqual(state["resume"]["resumed"],True)
        self.assertNotEqual(controller.overall_verdict(state),"COMPLETE")

    def test_lifecycle_unknown_stop_overrides_flat_funding_pass(self):
        campaign=controller.campaign_verdict(0,{"results":[]},1,ROOT)
        resumed=[]
        state,events,_,_=self.lifecycle(
            supervise_child=lambda child:{"child_exit_code":0,"child_fully_exited":True,
                "stop_reason":"UNKNOWN_STOP","campaign":campaign},
            reconcile=lambda:{"status":"PASS","balance_delta_wei":"0"},
            resume=lambda:resumed.append(1) or {"resumed":True})
        self.assertEqual(controller.overall_verdict(state),"UNKNOWN")
        self.assertEqual(len(resumed),1)
        self.assertNotEqual(controller.overall_verdict(state),"COMPLETE")

    def test_zero_results_is_degenerate_and_excluded(self):
        campaign=controller.campaign_verdict(2,{"results":[]},0,ROOT)
        state={"pause_attempted":True,"recorder_stopped":True,"child_fully_exited":True,
               "lock_free":True,"feed_connection_n":0,"campaign":campaign,"child_exit_code":2,
               "reconciliation":{"status":"PASS"},"resume":{"resumed":True}}
        self.assertEqual(campaign["status"],"DEGENERATE")
        self.assertFalse(campaign["included_in_total"])
        self.assertEqual(controller.overall_verdict(state),"DEGENERATE")

    def test_unknown_journal_stop_cannot_become_complete_with_flat_reconciliation(self):
        campaign=controller.campaign_verdict(0,{"results":[]},1,ROOT)
        state={"pause_attempted":True,"recorder_stopped":True,"child_fully_exited":True,
               "lock_free":True,"feed_connection_n":0,"campaign":campaign,"child_exit_code":0,
               "reconciliation":{"status":"PASS","balance_delta_wei":"0"},"resume":{"resumed":True}}
        self.assertEqual(campaign["status"],"UNKNOWN")
        self.assertEqual(controller.overall_verdict(state),"UNKNOWN")

    def test_launch_exception_still_reconciles_and_resumes_once_if_safe(self):
        events=[]
        def launch(): events.append("launch"); raise OSError("fake Popen failure")
        state,_,_,_=self.lifecycle(launch_child=launch,
            reconcile=lambda:events.append("reconcile") or {"status":"UNKNOWN"},
            resume=lambda:events.append("resume") or {"resumed":True})
        self.assertEqual(events.count("launch"),1); self.assertEqual(events.count("reconcile"),1)
        self.assertEqual(events.count("resume"),1); self.assertEqual(state["reconciliation"]["status"],"UNKNOWN")
        self.assertEqual(state["phase"],"EXCEPTION")

    def test_guard_records_terminal_without_alarm(self):
        with tempfile.TemporaryDirectory() as td:
            run=Path(td); (run/"controller-exit.json").write_text('{"status":"BLOCKED"}')
            original=controller._alive; controller._alive=lambda pid:False
            try: report=controller.controller_guard(123,run,"/notify",sleep=lambda _:None)
            finally: controller._alive=original
            self.assertEqual(report["classification"],"TERMINAL_RECORDED")
            self.assertTrue((run/"controller-guard-report.json").is_file())

    def test_root_watcher_suppresses_planned_pause_and_detects_overrun(self):
        import datetime as dt
        now=dt.datetime(2026,10,11,11,30,tzinfo=dt.timezone.utc)
        planned={"terminal":None,"planned":{"planned":True,"start_utc":"2026-10-11T11:29:00+00:00"},"controller_alive":True}
        self.assertEqual(root_watch.classify_state(planned,now)["classification"],"PLANNED_PAUSE_IN_PROGRESS")
        old={"terminal":None,"planned":{"planned":True,"start_utc":"2026-10-11T11:00:00+00:00"},"controller_alive":True}
        self.assertEqual(root_watch.classify_state(old,now)["classification"],"PLANNED_PAUSE_OVERRUN")

    def test_root_watcher_remains_live_until_resumed_health_watch_finishes(self):
        terminal={"terminal":{"status":"COMPLETE"},"controller_alive":False,
                  "resume_monitor":{"pid":303,"alive":True,"health_status":"PASS","sample_n":2}}
        self.assertEqual(root_watch.classify_state(terminal)["classification"],"TERMINAL_PASS_RESUME_WATCHING")
        terminal["resume_monitor"]["health_status"]="UNKNOWN"
        self.assertEqual(root_watch.classify_state(terminal)["classification"],"RESUMED_HEALTH_UNKNOWN")
        terminal["resume_monitor"].update(alive=False,watch_complete=False)
        self.assertEqual(root_watch.classify_state(terminal)["classification"],"TERMINAL_NONPASS")
        terminal["resume_monitor"].update(watch_complete=True,health_status="PASS")
        self.assertEqual(root_watch.classify_state(terminal)["classification"],"TERMINAL_PASS")

    def test_root_watcher_pair_requires_both_exact_argv_processes(self):
        original=root_watch.pid_matches
        try:
            root_watch.pid_matches=lambda pid,fragments: pid==101 and "--run" in fragments
            result=root_watch.verify_pair({"watcher_pid":101,"guard_pid":202,"run_path":"/home/ubuntu/ohio_research/r046-trigger-x"},
                                          Path("/tmp/r046-watch"),"watch.py")
        finally: root_watch.pid_matches=original
        self.assertEqual(result["status"],"BLOCKED")
        self.assertTrue(result["watcher_argv_match"]); self.assertFalse(result["guard_argv_match"])

    def test_root_watcher_pair_pass_requires_guard_parent_and_argv(self):
        original_match,original_parent=root_watch.pid_matches,root_watch.pid_parent
        try:
            root_watch.pid_matches=lambda pid,fragments: True
            root_watch.pid_parent=lambda pid:101 if pid==202 else None
            result=root_watch.verify_pair({"watcher_pid":101,"guard_pid":202,"run_path":"/home/ubuntu/ohio_research/r046-trigger-x"},
                                          Path("/tmp/r046-watch"),"watch.py")
        finally: root_watch.pid_matches,root_watch.pid_parent=original_match,original_parent
        self.assertEqual(result["status"],"PASS")


if __name__ == "__main__": unittest.main()
