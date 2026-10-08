import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import runner
from runner import current_sent_hashes, exact_feed_join, report_due, should_stop

class WatchTests(unittest.TestCase):
    def test_missing_feed_is_not_synthesized(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            (root/"files/run/window/state").mkdir(parents=True)
            (root/"files/run/window/state/events.jsonl").write_text('{"event_type":"order_sent","tx_hash":"0x'+'1'*64+'"}\n')
            self.assertEqual(current_sent_hashes(root),{"0x"+"1"*64})
            self.assertIsNone(exact_feed_join("0x"+"1"*64, []))
            self.assertIsNone(exact_feed_join("0x"+"1"*64, [{"raw":"0x"+"1"*64,"mono_ns":1}]))
            self.assertFalse((root/"files/decoded_feed.jsonl").exists())

    def test_old_ledger_does_not_count_and_only_actual_sent_counts(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td); base=root/"files"
            (base/"bridge-state/ledger").mkdir(parents=True)
            (base/"bridge-state/ledger/receipt_ledger.jsonl").write_text('{"tx_hash":"0x'+'a'*64+'"}\n')
            p=base/"run/window/state";p.mkdir(parents=True)
            (p/"events.jsonl").write_text('\n'.join([
                json.dumps({"event_type":"order_sent","tx_hash":"0x"+"b"*64}),
                json.dumps({"event_type":"order_skipped","tx_hash":"0x"+"c"*64}),
            ])+"\n")
            self.assertEqual(current_sent_hashes(root),{"0x"+"b"*64})

    def test_report_thresholds(self):
        self.assertFalse(report_due(9,0)); self.assertTrue(report_due(10,0))
        self.assertFalse(report_due(39,10)); self.assertTrue(report_due(40,10))

    def test_marked_fixed_first10_report_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as td:
            artifacts=Path(td)
            primary=artifacts/"ops/rusthot/P4_ROUND2_COMPETITION_CN.md"
            primary.parent.mkdir(parents=True)
            fixed="<!-- T006_FIXED_FIRST10 -->\nfixed first-ten snapshot\n"
            primary.write_text(fixed)
            report=artifacts/"ops/t2/feed/REPORT-T006.md"
            report.parent.mkdir(parents=True)
            report.write_text(fixed)
            snapshot=Path(td)/"snapshot"
            snapshot.mkdir()

            def fake_analyzer(argv,**kwargs):
                Path(argv[4]).write_text(json.dumps({"orders":[]}))
                return SimpleNamespace(returncode=0,stderr="")

            with patch.object(runner.subprocess,"run",side_effect=fake_analyzer):
                result=runner.write_competition_report(snapshot,artifacts,10,"window_end",sent_hashes=[])

            cumulative_compete=artifacts/"ops/rusthot/P4_ROUND2_COMPETITION_CUMULATIVE_CN.md"
            cumulative_report=artifacts/"ops/t2/feed/T006-logs/REPORT-T006-CUMULATIVE.md"
            self.assertEqual(primary.read_text(),fixed)
            self.assertEqual(report.read_text(),fixed)
            self.assertTrue(cumulative_compete.is_file())
            self.assertTrue(cumulative_report.is_file())
            self.assertEqual(Path(result["competition_report"]),cumulative_compete)
            self.assertEqual(Path(result["task_report"]),cumulative_report)

    def test_timeout_and_health_stops(self):
        self.assertEqual(should_stop(101,100,True,True),"deadline")
        self.assertEqual(should_stop(99,100,False,True),"head_lag_or_health")
        self.assertEqual(should_stop(99,100,True,False),"window_exit")
        self.assertIsNone(should_stop(99,100,True,True))

if __name__=="__main__": unittest.main()
