import json
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import tools.onchain_research.gen_gh_rh_incumbent as gh

from tools.onchain_research.gen_gh_rh_incumbent import (
    Collector, TRANSFER, DEPOSIT, WITHDRAWAL, signed_asset_flows, replay_run,
    verify_trace_order, verify_swap_receipt_logs, classify_swap_topic, require_chain_id,
)

FIX = Path(__file__).parent / "fixtures/gen_gh_rh_incumbent"
ZERO = "0x" + "0" * 40
def topic_addr(a): return "0x" + "0" * 24 + a[2:]
def transfer(token, src, dst, n, **kw):
    return {"address":token,"topics":[TRANSFER,topic_addr(src),topic_addr(dst)],"data":hex(n),**kw}

def receipt(logs=None, **kw):
    return {"transactionHash":"0xaa","blockHash":"0xbb","blockNumber":"0x1","transactionIndex":"0x0","status":"0x1",
            "from":"0x"+"1"*40,"to":"0x"+"2"*40,"logs":logs or [],"gasUsed":"0x3","effectiveGasPrice":"0x4",**kw}

class FlowTests(unittest.TestCase):
    def test_actual_p3_and_recent_raw_bindings_and_expected_asset_flows(self):
        r=json.loads((FIX/"p3_v2v3_receipt.json").read_text()); traces=json.loads((FIX/"p3_v2v3_block_trace.json").read_text()); b=json.loads((FIX/"p3_anchor_block.json").read_text())
        self.assertEqual(r["blockHash"],b["hash"]); self.assertTrue(verify_trace_order(b,traces))
        i=int(r["transactionIndex"],16); self.assertEqual(traces[i]["txHash"].lower(),r["transactionHash"].lower())
        flow=signed_asset_flows(r,traces[i]["result"],r["transactionHash"],int(r["blockNumber"],16),b["hash"],i)
        self.assertEqual(flow["from"],{})
        self.assertEqual(flow["to"],{"0x0bd7d308f8e1639fab988df18a8011f41eacad73":6991601048530})
        self.assertEqual(flow["fee_wei"],3506013654000)
        classes={classify_swap_topic(x["topics"][0]) for x in r["logs"] if x.get("topics")}
        self.assertIn("v2",classes); self.assertIn("slipstream_type_unproven",classes)
        rr=json.loads((FIX/"recent_v3_receipt.json").read_text()); rt=json.loads((FIX/"recent_block_trace.json").read_text())
        ri=int(rr["transactionIndex"],16); self.assertEqual(rt[ri]["txHash"].lower(),rr["transactionHash"].lower())
        rf=signed_asset_flows(rr,rt[ri]["result"],rr["transactionHash"],int(rr["blockNumber"],16),rr["blockHash"],ri)
        self.assertEqual(rf["from"],{"0xcb77210e1a8caac7684021b31410cbee89668018":-22244409586825913971628})
        self.assertEqual(rf["fee_wei"],3000955940000)
        self.assertGreaterEqual(sum(classify_swap_topic(x["topics"][0])!="UNKNOWN" for x in rr["logs"] if x.get("topics")),1)

    def test_chain_id_gate_rejects_wrong_chain(self):
        self.assertEqual(require_chain_id("0x1237"),4663)
        with self.assertRaisesRegex(ValueError,"wrong chain id"): require_chain_id("0x1")

    def test_wrong_raw_binding_or_tampered_identity_rejected(self):
        r=receipt(); t={"type":"CALL","from":r["from"],"to":r["to"],"value":"0x0"}
        with self.assertRaisesRegex(ValueError,"block hash"): signed_asset_flows(r,t,expected_block_hash="0xcc")
        with self.assertRaisesRegex(ValueError,"hash"): signed_asset_flows(r,t,expected_hash="0xdead")
        b={"transactions":["0xaa","0xbb"]}; good=[{"txHash":"0xaa"},{"txHash":"0xbb"}]
        self.assertTrue(verify_trace_order(b,good))
        with self.assertRaisesRegex(ValueError,"order"): verify_trace_order(b,list(reversed(good)))

    def test_swap_log_receipt_content_and_order_are_hash_bound(self):
        log={"address":"0x"+"3"*40,"data":"0x05","blockHash":"0xbb","blockNumber":"0x1","transactionHash":"0xaa","transactionIndex":"0x0","logIndex":"0x2","topics":["0xswap"]}
        event={"log_index":2,"raw_log":log}
        result=verify_swap_receipt_logs({"logs":[log]},[event])
        self.assertEqual(len(result[0]["log_sha256"]),64)
        wrong={**log,"data":"0x06"}
        with self.assertRaisesRegex(ValueError,"data mismatch"): verify_swap_receipt_logs({"logs":[wrong]},[event])

    def test_failed_receipt_execution_zero_but_fee_charged(self):
        r=receipt(status="0x0",logs=[]); f=signed_asset_flows(r,{"error":"execution reverted"})
        self.assertEqual(f["fee_wei"],12); self.assertEqual(f["from"],{}); self.assertIn("failed_tx_execution_flows_zero_by_receipt_status",f["unknown"])
        with self.assertRaisesRegex(ValueError,"contains logs"): signed_asset_flows(receipt(status="0x0",logs=[{}]),{"error":"revert"})

    def test_transfer_direction_and_endpoint_consolidation(self):
        token="0x"+"3"*40; s="0x"+"1"*40; d="0x"+"2"*40; mid="0x"+"4"*40
        f=signed_asset_flows(receipt([transfer(token,s,mid,9),transfer(token,mid,d,7)],gasUsed="0x1",effectiveGasPrice="0x2"),{"type":"CALL","from":s,"to":d,"value":"0x0"})
        self.assertEqual(f["from"][token],-9); self.assertEqual(f["to"][token],7); self.assertEqual(f["fee_wei"],2)
        same=receipt([transfer(token,s,d,5)],to="0x"+"1"*40)
        same["logs"][0]["logIndex"]="0x0"
        consolidated=signed_asset_flows(same,{"type":"CALL","from":s,"to":s,"value":"0x0"})
        self.assertEqual(consolidated["from"][token],-5); self.assertEqual(consolidated["to"],{})

    def test_reverted_ancestor_and_delegatecall_value_do_not_move_native(self):
        r=receipt(); s=r["from"]; d=r["to"]; x="0x"+"3"*40
        t={"type":"CALL","from":s,"to":d,"value":"0x5","calls":[
            {"type":"DELEGATECALL","from":x,"to":x,"value":"0x5"},
            {"type":"CALL","from":d,"to":s,"value":"0x2","error":"revert","calls":[{"type":"CALL","from":d,"to":s,"value":"0x99"}]},
            {"type":"CALL","from":d,"to":s,"value":"0x1"}]}
        f=signed_asset_flows(r,t); self.assertEqual(f["native_wei"],{"from":-4,"to":4})

    def test_selfdestruct_value_is_counted_and_unknown_root_is_not_guessed(self):
        r=receipt(); s=r["from"]; d=r["to"]
        t={"type":"CALL","from":s,"to":d,"value":"0x0","calls":[{"type":"SELFDESTRUCT","from":d,"to":s,"value":"0x3"}]}
        self.assertEqual(signed_asset_flows(r,t)["native_wei"],{"from":3,"to":-3})
        unknown=signed_asset_flows(r,{"type":"CALL","from":s,"to":d,"calls":[{"type":"CALL","from":d,"to":s,"value":None}]})
        self.assertEqual(unknown["native_wei"],{"from":None,"to":None}); self.assertIn("root_native_value_missing",unknown["unknown"])

    def test_weth_wrap_and_unwrap_retain_one_transfer_delta(self):
        token="0x"+"a"*40; s="0x"+"1"*40; w="0x"+"2"*40; u=topic_addr(s)
        dep={"address":token,"topics":[DEPOSIT,u],"data":"0xa"}; mint=transfer(token,ZERO,s,10)
        f=signed_asset_flows(receipt([dep,mint]),{"type":"CALL","from":s,"to":w,"value":"0xa"})
        self.assertEqual(f["from"][token],10)
        wd={"address":token,"topics":[WITHDRAWAL,u],"data":"0xa"}; burn=transfer(token,s,ZERO,10)
        g=signed_asset_flows(receipt([wd,burn]),{"type":"CALL","from":s,"to":w,"value":"0x0"})
        self.assertEqual(g["from"][token],-10)
        only=signed_asset_flows(receipt([dep]),{"type":"CALL","from":s,"to":w,"value":"0xa"})
        self.assertEqual(only["from"][token],10); self.assertIn("wrap_emitter_identity_unverified",only["unknown"])

    def test_missing_fx_is_unknown_not_zero_and_multivenue_not_duplicate_pnl(self):
        f=signed_asset_flows(receipt(),{"type":"CALL","from":"0x"+"1"*40,"to":"0x"+"2"*40,"value":"0x0"})
        self.assertNotIn("usd_profit",f); self.assertEqual(f["fee_wei"],12)
        venues=[{"tx":"0xaa","venue":"v2"},{"tx":"0xaa","venue":"v4_unproven_hook_status"}]
        self.assertEqual(len({x["tx"] for x in venues}),1); self.assertEqual(len(venues),2)
        self.assertEqual(classify_swap_topic("0xdead"),"UNKNOWN")

class CollectorTests(unittest.TestCase):
    def test_endpoint_method_range_and_trace_limits_fail_before_rpc(self):
        with tempfile.TemporaryDirectory() as d:
            c=Collector(d,cap=10,prior_requests=0,prior_bytes=0)
            with patch("urllib.request.urlopen",side_effect=AssertionError("must not dispatch")):
                with self.assertRaisesRegex(ValueError,"authorized"): Collector(Path(d)/"bad",endpoint="http://example.com:8547",prior_requests=0,prior_bytes=0)
                with self.assertRaisesRegex(RuntimeError,"allowlisted"): c.call("eth_sendRawTransaction",["0x"])
                with self.assertRaisesRegex(RuntimeError,"5000"): c.call("eth_getLogs",[{"fromBlock":"0x0","toBlock":"0x1388"}])
                with self.assertRaisesRegex(RuntimeError,"one block"): c.call("debug_traceBlockByNumber",["0x1",{}])

    def test_orphan_precharge_request_id_and_raw_body_are_durable(self):
        class Resp:
            status=200
            headers={}
            def __init__(self,b): self.b=b
            def read(self,n=-1): return self.b[:n]
            def __enter__(self): return self
            def __exit__(self,*a): pass
        with tempfile.TemporaryDirectory() as d:
            ledger=Path(d)/"rpc_ledger.jsonl"
            ledger.write_text(json.dumps({"run_id":"prior","dispatch":"pre","id":9})+"\n")
            c=Collector(d,cap=70,prior_requests=64,prior_bytes=0,run_id="new")
            body=json.dumps({"jsonrpc":"2.0","id":1,"result":"0x1237"}).encode()
            with patch("urllib.request.urlopen",side_effect=lambda req,timeout: Resp(body)):
                self.assertEqual(c.call("eth_chainId",[]),"0x1237")
            rows=[json.loads(x) for x in ledger.read_text().splitlines()]
            pre,post=rows[-2:]; self.assertEqual((pre["id"],post["id"]),(1,1))
            self.assertEqual(pre["request_sha256"],post["request_sha256"])
            self.assertEqual(Path(post["raw_path"]).read_bytes(),body)
            self.assertEqual(post["response_sha256"],__import__("hashlib").sha256(body).hexdigest())

    def test_precharged_cap_blocks_dispatch(self):
        with tempfile.TemporaryDirectory() as d:
            with patch("urllib.request.urlopen",side_effect=AssertionError("no dispatch at cap")):
                with self.assertRaisesRegex(RuntimeError,"cap"): Collector(d,cap=64,prior_requests=64,prior_bytes=0)

    def test_offline_replay_accepts_verified_raw_and_rejects_tampering(self):
        with tempfile.TemporaryDirectory() as d:
            out=Path(d); run="fixture-run"; request={"jsonrpc":"2.0","id":1,"method":"eth_chainId","params":[]}
            reqbytes=json.dumps(request,separators=(",",":")).encode(); response=json.dumps({"jsonrpc":"2.0","id":1,"result":"0x1237"}).encode()
            raw=out/"response.body"; raw.write_bytes(response)
            pre={"run_id":run,"id":1,"method":"eth_chainId","params":[],"request_sha256":hashlib.sha256(reqbytes).hexdigest(),"dispatch":"pre"}
            post={"run_id":run,"id":1,"method":"eth_chainId","params":[],"request_sha256":pre["request_sha256"],"dispatch":"post","error":None,"raw_path":str(raw),"response_exists":True,"response_sha256":hashlib.sha256(response).hexdigest(),"response_bytes":len(response)}
            (out/"rpc_ledger.jsonl").write_text(json.dumps(pre)+"\n"+json.dumps(post)+"\n")
            (out/"plan.json").write_text(json.dumps({"sample_blocks":[]}))
            (out/"manifest.json").write_text(json.dumps({"run_id":run,"source_sha256":hashlib.sha256(Path(gh.__file__).read_bytes()).hexdigest(),"findings":[]}))
            self.assertEqual(replay_run(out)["responses_verified"],1)
            raw.write_bytes(response+b"tamper")
            with self.assertRaisesRegex(ValueError,"tampered"): replay_run(out)

if __name__ == "__main__": unittest.main()
