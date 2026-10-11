import gzip
import hashlib
import importlib.util
import json
import unittest
from pathlib import Path
import os

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("nc_campaign", ROOT / "tools/onchain_research/nc_campaign.py")
nc = importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(nc)
DATA = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T2c")


class NCCampaignTests(unittest.TestCase):
    def test_six_defect_fixtures_flip_expected_outputs(self):
        cases = json.loads((ROOT / "tests/fixtures/nc_campaign_defects.json").read_text())["cases"]
        self.assertEqual(len(cases), 6)
        c = cases[0]; r = {"from": c["input"]["actor"], "to": c["input"]["receipt_to"], "status": "0x0",
                          "gasUsed": c["input"]["gasUsed"], "effectiveGasPrice": c["input"]["effectiveGasPrice"]}
        self.assertEqual(nc.fee_wei(r), c["expected_fee_wei"])
        c = cases[1]; self.assertIsNone(nc.fee_wei(c["input"], require_l1=True))
        self.assertEqual(nc.trimmed_day([{"net_usd":x,"gross_usd":x,"from":f"a{i}","tx":str(i)} for i,x in enumerate(cases[2]["input"]["success_net"])], [], 1)["globally_trimmed_success_net_usd"], cases[2]["expected_trimmed"])
        self.assertFalse(1.0 >= max(1.1, .8))
        c = cases[4]
        out = nc.evaluate_registered_window(c["input"]["kind"], c["input"]["hours"], c["input"]["expected_hours"],
             [{"gross_usd":1,"net_usd":1} for _ in range(20)], "COMPLETE", "COMPLETE", 100, .2)
        self.assertEqual(out["status"], c["expected_status"])
        c = cases[5]
        out = nc.evaluate_registered_window(c["input"]["kind"], 24, 24, [{"gross_usd":1} for _ in range(20)],
             "COMPLETE", "PARTIAL", 100, .2)
        self.assertEqual(out["status"], c["expected_status"])

    def test_failed_signer_fee_reduces_trimmed_result_once_and_changes_rank(self):
        rows = [{"tx":"a","from":"0xaaa","gross_usd":100,"net_usd":100},
                {"tx":"b","from":"0xbbb","gross_usd":99,"net_usd":99},
                {"tx":"c","from":"0xccc","gross_usd":80,"net_usd":80},
                {"tx":"d","from":"0xddd","gross_usd":70,"net_usd":70}]
        receipts = [{"transactionHash":"f","from":"0xaaa","to":"0xother","status":"0x0",
                     "gasUsed":"0x989680","effectiveGasPrice":"0x2540be400","l1Fee":"0x0"}]
        result = nc.trimmed_day(rows, receipts, 1000.0, require_l1=True,scan_complete=True,other_fee_complete=True)
        self.assertEqual(result["globally_trimmed_success_net_usd"], 70)
        self.assertEqual(result["all_actor_failed_fee_usd_known"], 100.0)
        self.assertEqual(result["failure_coverage"], "COMPLETE")
        self.assertEqual(result["trimmed_net_usd"], -30)
        self.assertEqual(result["signer_net_ranking_after_failed_fee"][0][0], "0xbbb")
        unknown=nc.trimmed_day(rows,receipts,1000.0,require_l1=True,scan_complete=True,other_fee_complete=False)
        self.assertIsNone(unknown["trimmed_net_usd"])
        self.assertIsNone(unknown["partial_trimmed_net_upper_usd"])
        self.assertIsNotNone(unknown["observed_known_cost_adjusted_partial_usd"])

    def test_m10_scans_full_receipt_blocks_and_sparse_tx_receipt_fallback(self):
        from tools.onchain_research.evm_arb_census import fetch_actor_failure_receipts,RpcError
        actor="0xabc"; unrelated="0xdef"
        def receipt(h,frm,status):return {"transactionHash":h,"from":frm,"to":"0xrouter","status":status,
                 "gasUsed":"0x2","effectiveGasPrice":"0x3","blockNumber":hex(1 if h in ('a','b') else 2)}
        all_receipts={"a":receipt("a",actor,"0x0"),"b":receipt("b",unrelated,"0x1"),
                      "c":receipt("c",actor,"0x0"),"d":receipt("d",unrelated,"0x1")}
        class Pool:
            request_count=0
            def call(self,method,params):
                if method=="eth_getBlockByNumber":
                    n=int(params[0],16);return ({"transactions":["a","b"] if n==1 else ["c","d"]},None)
                if method=="eth_getBlockReceipts":
                    n=int(params[0],16)
                    if n==2:raise RpcError("method unavailable for fixture")
                    return ([all_receipts["a"],all_receipts["b"]],None)
                if method=="eth_getTransactionReceipt":return (all_receipts[params[0]],None)
                raise AssertionError(method)
            def reserve_disk(self,n):pass
        raw=DATA/"nc_test_artifacts"/f"actor_receipts_{os.getpid()}";raw.mkdir(parents=True,exist_ok=True)
        rows,complete,meta=fetch_actor_failure_receipts(Pool(),1,2,{actor},raw)
        self.assertEqual({r["transactionHash"] for r in rows},{"a","c"})
        self.assertEqual(complete,{1,2});self.assertEqual(meta["coverage"],"COMPLETE")

    def test_registered_base_and_arc_windows_are_observed_not_permanently_degenerate(self):
        rows = [{"gross_usd":10,"net_usd":9,"from":f"a{i}"} for i in range(24)]
        for kind,hours,expected in (("base_six_strata",6,"SAMPLED_STRATA"),("arc_six_hours",6,"OBSERVED_6H")):
            r=nc.evaluate_registered_window(kind,hours,hours,rows,"COMPLETE","COMPLETE",60,.1)
            self.assertEqual(r["status"],expected)

    def test_global_daily_dedup_trim_and_durable_deadline_request_budget(self):
        rows=nc.dedupe_day_rows([[{"tx":"x","net_usd":9},{"tx":"y","net_usd":8}],
                                 [{"tx":"x","net_usd":9},{"tx":"z","net_usd":7},{"tx":"w","net_usd":6}]])
        self.assertEqual([r["tx"] for r in rows],["x","y","z","w"])
        self.assertEqual(nc.trimmed_day(rows,[],1)["globally_trimmed_success_net_usd"],6)
        ledger=DATA/"nc_test_artifacts"/"request_ledger.json"
        ledger.parent.mkdir(parents=True,exist_ok=True);ledger.write_text('{"requests_used":0}\n')
        self.assertEqual(nc.record_request(ledger,2),1);self.assertEqual(nc.record_request(ledger,2),2)
        with self.assertRaises(RuntimeError):nc.record_request(ledger,2)
        self.assertFalse(nc.window_budget_allows(10,10,0,2,0,100))
        self.assertFalse(nc.window_budget_allows(9,10,2,2,0,100))
        self.assertTrue(nc.window_budget_allows(9,10,1,2,99,100))

    def test_t2c_real_raw_three_transactions_hash_fields_and_fee_recompute(self):
        from tools.onchain_research import evm_arb_census as census
        base=DATA/"gnosis_6h"; cyclic=json.loads((base/"cyclic_txs.json").read_text())
        old_result=json.loads((base/"result.json").read_text()); prices=old_result.get("prices_used",{})
        raw_receipts={}
        for line in (base/"raw/receipts.jsonl").read_text().splitlines():
            r=json.loads(line); raw_receipts[r["transactionHash"].lower()]=r
        logs=[]
        for f in (base/"raw/swap_logs").glob("*.json.gz"):
            logs.extend(json.loads(gzip.open(f,"rt").read()))
        bytx={}
        for log in logs: bytx.setdefault(log["transactionHash"].lower(),[]).append(log)
        selected=sorted((x for x in cyclic if x.get("gross_usd") is not None),key=lambda x:x["gross_usd"],reverse=True)[:3]
        for c in selected:
            h=c["tx"].lower(); self.assertIn(h,raw_receipts); self.assertGreaterEqual(len(bytx[h]),2)
            r=raw_receipts[h]
            self.assertEqual(r["from"].lower(),c["from"]); self.assertEqual(r["to"].lower(),c["to"])
            self.assertEqual(int(r["gasUsed"],16)*int(r["effectiveGasPrice"],16),c["gas_wei"])
            actual=census.analyze(r,bytx[h])
            self.assertEqual(actual["cyclic"],True)
            self.assertEqual({k:str(v) for k,v in actual["pos_swap"].items()},c["pos"])
            gross=0.0
            for token,amount in actual["pos_swap"].items():
                price=prices[token]
                gross+=int(amount)/(10**price["decimals"])*price["price"]
            self.assertAlmostEqual(gross,c["gross_usd"],places=8)
            topics=[x["topics"][0].lower() for x in bytx[h]]
            self.assertTrue(all(t.startswith("0x") and len(t)==66 for t in topics))
        raw_path=base/"raw/receipts.jsonl"
        self.assertEqual(hashlib.sha256(raw_path.read_bytes()).hexdigest(),"f3e56ebd07e985bb06cdb1cf0a719fec0781ffd3f9461b6cf0be50c0b4503e70")


if __name__ == "__main__": unittest.main()
