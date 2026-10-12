import json, os, tempfile, unittest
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

if __name__=="__main__":unittest.main(verbosity=2)
