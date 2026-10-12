import asyncio, json, os, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from eth_account import Account
from eth_utils import keccak
from hexbytes import HexBytes
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from research import a1_flashblock_order as a1
from research import a3_transmit_positions as a3
from research import s0_shadow_sign as s0
from research import s0_continuous as s0c
from research import schema_validation as schema

class A1Tests(unittest.TestCase):
    def test_raw_typed_transaction_priority_and_sort(self):
        acct=Account.create()
        def signed(priority,maximum):
            return "0x"+bytes(acct.sign_transaction({"chainId":8453,"nonce":priority,"to":"0x0000000000000000000000000000000000000001","value":0,"gas":21000,"maxFeePerGas":maximum,"maxPriorityFeePerGas":priority,"type":2}).raw_transaction).hex()
        self.assertEqual(a1.effective_tip(signed(7,30),20),7)
        self.assertEqual(a1.effective_tip(signed(15,30),20),10)
        self.assertEqual(a1.analyze_frame([signed(15,30),signed(7,30)],20)["sorted_desc"],True)
        self.assertEqual(a1.analyze_frame([signed(7,30),signed(15,30)],20)["inversions"],1)
    def test_index_zero_base_fee_and_transactions_decode(self):
        p={"index":0,"base":{"base_fee_per_gas":"0x64"},"diff":{"transactions":["0x01"]}}
        self.assertEqual(a1.get_base_fee(p),100);self.assertEqual(a1.tx_list(p),["0x01"])

class A3Tests(unittest.TestCase):
    def setUp(self):
        self._temp_dir = tempfile.TemporaryDirectory()
        self._orig_guard_dir = os.environ.get("C2_RPC_GUARD_DIR")
        os.environ["C2_RPC_GUARD_DIR"] = self._temp_dir.name

    def tearDown(self):
        if self._orig_guard_dir is not None:
            os.environ["C2_RPC_GUARD_DIR"] = self._orig_guard_dir
        else:
            os.environ.pop("C2_RPC_GUARD_DIR", None)
        self._temp_dir.cleanup()

    def test_metrics_use_tx_position_receipt_gas_and_fill(self):
        block={"transactions":[{"hash":"0xaa"},{"hash":"0xbb"}],"gasUsed":"0x64","gasLimit":"0xc8"}
        receipts=[{"transactionHash":"0xaa","gasUsed":"0x14"},{"transactionHash":"0xbb","gasUsed":"0x50"}]
        logs=[{"transactionHash":"0xbb","blockNumber":"0x10","address":"0xfeed","topics":[a3.TOPIC]}]
        row=a3.calculate(block,receipts,logs)[0]
        self.assertEqual(row["tx_index"],1);self.assertEqual(row["total_transactions"],2)
        self.assertAlmostEqual(row["gas_percentile_before"],.2);self.assertAlmostEqual(row["block_fill"],.5)
    def test_http_error_stops_without_retry_and_request_has_ua(self):
        import urllib.error
        calls=[]
        def bad(req,timeout):
            calls.append(req)
            raise urllib.error.HTTPError(req.full_url,429,"rate",{},None)
        gate=a3.RpcGate("https://example.invalid",opener=bad)
        with self.assertRaisesRegex(RuntimeError,"HTTP 429"):
            gate.call("eth_blockNumber",[])
        self.assertEqual(len(calls),1);self.assertEqual(calls[0].get_header("User-agent"),"c112p-probe/1.0")
    def test_rate_gate_sleeps_to_one_request_per_second(self):
        times=[0.0]; calls=[]
        class Resp:
            status=200
            def __enter__(self):return self
            def __exit__(self,*a):pass
            def read(self):return b'{"result":"0x1"}'
        def opener(req,timeout):calls.append(times[0]);return Resp()
        def sleep(s):times[0]+=s
        def clock():return times[0]
        gate=a3.RpcGate("https://example.invalid",opener=opener,clock=clock,sleeper=sleep)
        gate.call("a",[]);gate.call("b",[])
        self.assertGreaterEqual(calls[1]-calls[0],1.0)

class S0Tests(unittest.TestCase):
    def test_signs_only_and_reports_hash_without_raw_tx(self):
        acct=Account.create()
        with tempfile.TemporaryDirectory() as d:
            key=Path(d)/"probe_key";key.write_text(acct.key.hex());key.chmod(0o600)
            ev={"event_id":"evt-1","chain_id":8453,"nonce":0,"to":"0x0000000000000000000000000000000000000001","data":"0x1234","gas":21000,"max_fee_per_gas":30,"max_priority_fee_per_gas":5,"base_fee_per_gas":20,"candidate_frame_index":3,"candidate_frame_priority_fees_wei":[4,5,8]}
            row=s0.sign_event(ev,key)
            self.assertEqual(row["signer"],acct.address);self.assertEqual(row["priority_fee_wei"],5)
            self.assertEqual(row["predicted_position_zero_based"],2);self.assertNotIn("raw_transaction",row)
            self.assertRegex(row["tx_hash"],r"^0x[0-9a-f]{64}$")
    def test_rejects_weak_permissions_and_non_base(self):
        with tempfile.TemporaryDirectory() as d:
            key=Path(d)/"key";key.write_text(Account.create().key.hex());key.chmod(0o644)
            with self.assertRaises(PermissionError):s0.sign_event({"chain_id":8453},key)
            key.chmod(0o600)
            with self.assertRaisesRegex(ValueError,"8453"):s0.sign_event({"chain_id":1},key)
    def test_continuous_runner_matches_only_joined_position_and_next_frame(self):
        pos={"market_id":"0xAA","borrower":"0xBb","first_liq_block_B0":99}
        template={"market_id":"0xaa","borrower":"0xbb","signal_block":100,"signal_fb_index":2,
            "nonce":1,"to":"0x0000000000000000000000000000000000000001","data":"0x1234","gas":500000,
            "max_fee_per_gas":50,"max_priority_fee_per_gas":5,"base_fee_per_gas":40}
        self.assertIsNone(s0c.match_candidate(pos,template,100,2))
        matched=s0c.match_candidate(pos,template,100,3)
        self.assertEqual(matched["candidate_frame_index"],3);self.assertTrue(matched["event_id"].startswith("100:"))
        self.assertIsNone(s0c.match_candidate(pos,template,101,3))

class R12ASchemaTests(unittest.TestCase):
    FIXTURES=Path(__file__).resolve().parent/"fixtures"
    def test_real_recorded_observer_quote_and_registry_fixtures_validate(self):
        positions=schema.read_validated_jsonl(self.FIXTURES/"positions_liq.head5.jsonl",schema.observer_issues)
        quotes=schema.read_validated_jsonl(self.FIXTURES/"route_quotes.head5.jsonl",schema.route_quote_issues)
        registry=schema.read_validated_jsonl(self.FIXTURES/"collateral_registry.head5.jsonl",schema.registry_row_issues)
        self.assertEqual(len(positions),5);self.assertEqual(len(quotes),5);self.assertEqual(len(registry),5)

    def test_missing_observer_field_alerts_and_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/"positions.jsonl";path.write_text(json.dumps({"market_id":"0x"+"11"*32})+"\n")
            with self.assertRaisesRegex(schema.SchemaValidationError,"borrower"):
                schema.read_validated_jsonl(path,schema.observer_issues)
            alert=Path(str(path)+".schema_alerts.jsonl")
            row=json.loads(alert.read_text().splitlines()[0])
            self.assertEqual(row["line_no"],1);self.assertTrue(any("borrower" in x for x in row["issues"]))

    def test_missing_quote_and_registry_fields_report_the_field(self):
        with tempfile.TemporaryDirectory() as td:
            quote_path=Path(td)/"quotes.jsonl"
            with self.assertRaises(schema.SchemaValidationError):
                schema.validate_or_alert({},schema.route_quote_issues,quote_path,3)
            quote_alert=json.loads(Path(str(quote_path)+".schema_alerts.jsonl").read_text())
            self.assertTrue(any("market_params" in x for x in quote_alert["issues"]))
            registry_path=Path(td)/"registry.json"
            registry_path.write_text(json.dumps({"schema_version":1,"markets":[]}))
            with self.assertRaises(schema.SchemaValidationError):schema.read_registry(registry_path)
            registry_alert=json.loads(Path(str(registry_path)+".schema_alerts.jsonl").read_text())
            self.assertTrue(any("chain_id" in x for x in registry_alert["issues"]))

    def test_wrong_observer_type_alerts_with_row_number(self):
        row={"market_id":"0x"+"11"*32,"borrower":"0x"+"22"*20,
             "first_liq_block_B0":"99","block_timestamp":123,"hf_at_b0":0.99,
             "borrow_assets_raw":"100","max_borrow_raw":"90","b0_censored":False}
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/"positions.jsonl";path.write_text(json.dumps(row)+"\n")
            with self.assertRaisesRegex(schema.SchemaValidationError,"first_liq_block_B0 must be a positive integer"):
                schema.read_validated_jsonl(path,schema.observer_issues)
            alert=json.loads(Path(str(path)+".schema_alerts.jsonl").read_text())
            self.assertEqual(alert["line_no"],1)

    def test_s0_rejects_missing_observer_before_opening_flashblocks(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);observer=root/"positions.jsonl";observer.write_text("{}\n")
            candidates=root/"candidates.jsonl";candidates.write_text("{}\n")
            result=asyncio.run(s0c.run(observer,candidates,root/"key",root/"out",root/"stop",1))
            self.assertEqual(result["status"],"stopped_schema_validation")
            self.assertTrue(Path(str(observer)+".schema_alerts.jsonl").exists())

class ReconcileTests(unittest.TestCase):
    def test_daily_reconciliation_marks_unknowns_and_sums_realized(self):
        # A failed receipt has no Liquidated log and its realized profit is exactly zero.
        result=[{"tx_hash":"0xaa","utc_day":"2026-10-12","status":0,"receipt":{"status":"0x0","gasUsed":"0x5208","effectiveGasPrice":"0x1"},"loan_token":"0x11"}]
        fees=[{"tx_hash":"0xaa","cost_usd":0.2}]
        sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"sender"))
        from reconcile_daily import reconcile_rows
        row=reconcile_rows(result,fees,"2026-10-12","0x99",{}, {})
        self.assertTrue(row["reconciled"]);self.assertAlmostEqual(row["net_pnl_usd"],-0.2)
        row=reconcile_rows(result,[],"2026-10-12","0x99",{}, {})
        self.assertFalse(row["reconciled"]);self.assertIsNone(row["net_pnl_usd"])

if __name__=="__main__":unittest.main(verbosity=2)

class E1Tests(unittest.TestCase):
    def _winner(self, h, fee="2.0", k=0):
        return {"txhash":h,"gas_used":100000,"eth_price_usd":2000,"base_fee_per_gas_gwei":1,
                "l1_fee_usd":0.1,"gross_bonus_usd":100,"priority_fee_per_gas_gwei":fee,
                "liquidator":"0xabc","estimated_flashblock":2}
    def test_c107_minimum_bid_plus_one_wei_and_exact_cost(self):
        from research.e1_bid_economics import load_crash_events
        h="0x"+"11"*32
        winners=[self._winner(h)]
        krows=[{"txhash":h,"k":0}]
        a4=[{"tx_hash":h,"priority_fee_gwei":3.0}]
        events,meta=load_crash_events(winners,krows,a4)
        row=events[0]
        self.assertEqual(row["required_priority_fee_wei"],3000000001)
        self.assertAlmostEqual(float(row["priority_cost_usd"]),0.6000000002,places=8)
        self.assertEqual(meta["k_counts"],{"k0":1})
        self.assertAlmostEqual(float(row["net_at_threshold_usd"]),99.0999999998,places=7)
    def test_quiet_candidates_bootstrap_same_k_fee_and_x_caps(self):
        from research.e1_bid_economics import load_crash_events,summarize
        h1="0x"+"22"*32; h2="0x"+"33"*32
        crash,_=load_crash_events([self._winner(h1,fee="2.0")],[{"txhash":h1,"k":1}],[])
        quiet,meta=__import__("research.e1_bid_economics",fromlist=["load_quiet_events"]).load_quiet_events(
            [{"txhash":h2,"k":1}],
            [{"txhash":h2,"day":"2026-09-01","exit_pre_gas_usd":100,"gas_used":100000,"eth_px_usd":2000,"gas_usd":0.5}],crash)
        self.assertEqual(meta["unique_quiet_candidates"],1)
        self.assertEqual(len(quiet),1)
        self.assertTrue(quiet[0]["net_is_conservative_lower_bound"])
        result=summarize(crash+quiet,30)
        self.assertEqual(result["quiet"]["x_10"]["wins_expected_or_observed"],1.0)
        self.assertEqual(result["crash"]["x_10"]["wins_expected_or_observed"],1.0)
    def test_c1_exitnet_hash_join_and_k_filter(self):
        from research.e1_bid_economics import load_crash_events,load_quiet_events
        h="0x"+"44"*32; other="0x"+"55"*32
        crash,_=load_crash_events([self._winner(h)],[{"txhash":h,"k":1}],[])
        quiet,meta=load_quiet_events([{"txhash":other,"k":1}],
            [{"txhash":other,"day":"2026-10-08","exit_pre_gas_usd":10,"gas_used":1,"eth_px_usd":1000}],crash)
        self.assertEqual(quiet,[])
        self.assertEqual(meta["matched_by_txhash"],1)
        self.assertEqual(meta["filtered"]["crash_date_excluded_from_quiet"],1)
