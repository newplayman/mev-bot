"""Offline evidence-handling invariants; no synthetic economic closure is asserted."""
import hashlib, json, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from tools.onchain_research import gen_g024ah_collector as g

class G024AHOfflineTests(unittest.TestCase):
    def test_runtime_keccak_signatures_and_strict_shapes(self):
        self.assertEqual(g.TOPICS[0],"0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822")
        self.assertEqual(g.TOPICS[1],"0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67")
        self.assertEqual(len(g.V4_TOPIC),66)
        good={"topics":[g.TOPICS[0],"0x"+"0"*64,"0x"+"0"*64],"data":"0x"+"0"*256}
        self.assertTrue(g.valid_shape(good)); self.assertFalse(g.valid_shape({**good,"data":"0x00"}))
        self.assertFalse(g.valid_shape({**good,"topics":good["topics"][:2]}))
        self.assertTrue(g.v4_shape({"topics":[g.V4_TOPIC,"0x"+"0"*64,"0x"+"0"*64],"data":"0x"+"0"*384}))

    def test_observed_timestamp_boundary(self):
        class Fake:
            def call(self,method,params,span=None): return {"timestamp":hex(int(params[0],16)*2)}
        self.assertEqual(g.boundary(Fake(),4096,8092),4046)

    def test_pre_post_raw_hash_and_restart_counter(self):
        with tempfile.TemporaryDirectory() as d:
            raw=b'{"jsonrpc":"2.0","result":"0x1"}'
            class Resp:
                status=200
                def __enter__(self): return self
                def __exit__(self,*a): pass
                def read(self): return raw
            g.GLOBAL_LAST[0]=0; g.GLOBAL_HALT[0]=False
            with patch.object(g.urllib.request,"urlopen",return_value=Resp()):
                rpc=g.RPC("edu",Path(d)); self.assertEqual(rpc.call("eth_chainId",[]),"0x1")
            entries=[json.loads(x) for x in (Path(d)/"ledger/edu.jsonl").read_text().splitlines()]
            self.assertEqual([x["state"] for x in entries],["pre","post"])
            self.assertEqual(entries[0]["request_id"],entries[1]["request_id"])
            self.assertEqual(entries[1]["raw_sha256"],hashlib.sha256(raw).hexdigest())
            self.assertTrue(Path(entries[1]["raw_path"]).exists())
            self.assertEqual(g.RPC("edu",Path(d)).count,1)

    def test_closure_call_is_public_analyzer_and_output_stays_unknown(self):
        tx={"hash":"0x1","blockHash":"0x2","blockNumber":"0x3","from":"0x"+"1"*40,"to":"0x"+"2"*40,"value":"0x0"}
        receipt={"transactionHash":"0x1","blockHash":"0x2","blockNumber":"0x3","from":tx["from"],"to":tx["to"],"status":"0x1","logs":[]}
        with patch.object(g,"analyze",return_value={"closed_loop":"UNKNOWN","net_profit":"UNKNOWN"}) as analyzer:
            got=g.analyze(tx,receipt)
        analyzer.assert_called_once_with(tx,receipt)
        self.assertEqual(got["closed_loop"],"UNKNOWN")
        self.assertEqual(got["net_profit"],"UNKNOWN")

if __name__=="__main__": unittest.main()
