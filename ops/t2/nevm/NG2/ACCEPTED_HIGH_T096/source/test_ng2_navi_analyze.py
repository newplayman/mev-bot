import csv
import hashlib
import json
import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import ng2_navi_analyze as ng2


class NaviEconomicTests(unittest.TestCase):
    def test_frozen_event_counts_match_nf_result(self):
        events = ng2.parse_events()
        self.assertEqual(len(events), 2242)
        self.assertEqual(len({e["transaction"]["digest"] for e in events}), 2236)
        self.assertEqual(len({e["contents"]["json"]["sender"] for e in events}), 53)

    def test_daily_output_covers_exactly_30_days(self):
        with (Path("ops/t2/nevm/NG2/navi_daily.csv")).open() as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 30)
        self.assertEqual(rows[0]["period_start_utc"], "2026-09-11T09:42:25Z")
        self.assertEqual(rows[-1]["period_end_exclusive_utc"], "2026-10-11T09:42:25Z")
        self.assertEqual(sum(int(r["event_count"]) for r in rows), 2242)
        self.assertTrue(all("gross_mark_to_market_usd" in r for r in rows))
        result = json.loads(Path("ops/t2/nevm/NG2/RESULT.json").read_text())
        self.assertEqual(result["priced_event_coverage"], "2218/2242")
        self.assertEqual(result["gross_mark_to_market_usd_total"], "UNKNOWN")

    def test_threshold_can_flip_and_missing_data_stays_blocked(self):
        self.assertEqual(ng2.judge(Decimal("1000"), Decimal("0.05")), "FORWARD_CANDIDATE")
        self.assertEqual(ng2.judge(Decimal("1000"), Decimal("0.10")), "FORWARD_CANDIDATE")
        self.assertEqual(ng2.judge(Decimal("100"), Decimal("0.05")), "NOT_CANDIDATE")
        self.assertEqual(ng2.judge(None, Decimal("0.10")), "DATA_BLOCKED")

    def test_all_ng2_recorded_responses_match_manifest_hashes(self):
        for line in (ng2.NG / "raw_manifest.jsonl").read_text().splitlines():
            row = json.loads(line)
            raw = ng2.NG / row["response_file"]
            self.assertTrue(raw.is_file(), row["seq"])
            self.assertEqual(hashlib.sha256(raw.read_bytes()).hexdigest(), row["response_sha256"], row["seq"])

    def test_sampled_ptbs_use_explicit_oracle_and_flash_calls(self):
        tx = json.loads((ng2.NG / "raw/000004.response.json").read_text())["data"]
        max_tx = tx["max_asset0"]["transactionJson"]["kind"]["programmableTransaction"]["commands"]
        multi_tx = tx["multi_event_7"]["transactionJson"]["kind"]["programmableTransaction"]["commands"]
        names = [c["moveCall"]["module"] + "::" + c["moveCall"]["function"] for c in max_tx if "moveCall" in c]
        self.assertIn("oracle_pro::update_single_price_v3", names)
        self.assertTrue(any("flash" in x for x in names))
        names_multi = [c["moveCall"]["module"] + "::" + c["moveCall"]["function"] for c in multi_tx if "moveCall" in c]
        self.assertIn("oracle_pro::update_single_price_v3", names_multi)
        oracle = next(c["moveCall"] for c in max_tx if "moveCall" in c and c["moveCall"]["module"] == "oracle_pro")
        self.assertTrue(oracle["arguments"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
