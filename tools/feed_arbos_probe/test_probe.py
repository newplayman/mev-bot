import importlib.util
import pathlib
import sys
import unittest

SCRIPT = pathlib.Path(__file__).with_name("probe.py")
spec = importlib.util.spec_from_file_location("probe", SCRIPT)
probe_mod = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = probe_mod
spec.loader.exec_module(probe_mod)


def h(n):
    return "0x" + format(n, "064x")


def make_block(n, full=True):
    parent_hash = h(n - 1)
    tx_hash = h(10000 + n)
    words = [0, 0x123, n, 1]
    data = "0x" + probe_mod.START_BLOCK_SELECTOR + "".join(format(w, "064x") for w in words)
    tx = {"hash": tx_hash, "type": "0x6a", "transactionIndex": "0x0", "from": probe_mod.SYSTEM_ADDRESS,
          "to": probe_mod.SYSTEM_ADDRESS, "input": data}
    out = {"number": hex(n), "hash": h(n), "parentHash": parent_hash, "stateRoot": h(5000 + n)}
    if full:
        out["transactions"] = [tx]
    return out


class FakeTransport:
    def __init__(self, *, p4_hook=None, error_at=None, chain_id="0x1237", trace_empty=False):
        self.calls=[]; self.p4_hook=p4_hook; self.error_at=error_at; self.chain_id=chain_id; self.trace_empty=trace_empty
        self.blocks={n:make_block(n) for n in range(97,101)}
    def call(self, method, params, timeout_s):
        self.calls.append((method,params,timeout_s))
        if self.error_at == len(self.calls): raise OSError("fake timeout")
        if self.p4_hook: self.p4_hook(len(self.calls))
        if method=="web3_clientVersion":return "nitro/fake"
        if method=="eth_chainId":return self.chain_id
        if method=="eth_getBlockByNumber":
            if params[0]=="latest": return self.blocks[100]
            return self.blocks[int(params[0],16)]
        if method=="eth_getBlockByHash":
            return next(b for b in self.blocks.values() if b["hash"]==params[0])
        if method=="eth_getTransactionReceipt":
            txhash=params[0]
            block=next(b for b in self.blocks.values() if b["transactions"][0]["hash"]==txhash)
            return {"transactionHash":txhash,"blockHash":block["hash"],"blockNumber":block["number"],"transactionIndex":"0x0","status":"0x1","logs":[]}
        if method=="debug_traceTransaction":
            if self.trace_empty:return {"pre":{},"post":{}}
            account="0x0000000000000000000000000000000000000001"
            return {"pre":{account:{"storage":{"0x1":"0x0"}}},"post":{account:{"storage":{"0x1":"0x2"}}}}
        if method=="debug_traceBlockByHash": raise AssertionError("full-block trace must never be called")
        raise AssertionError("unexpected method: "+method)


def ready():
    return {"schema":"feed_shadow_live.event.v1","kind":"observed","received_mono_ns":1000,"clock_domain":"host_monotonic",
            "collector_start":{"feed_host":probe_mod.EXPECTED_FEED_HOST,"clock_implementation":"clock_gettime(CLOCK_MONOTONIC)"},
            "collector":{"kind":"channels_ready","mono_ns":900}}


class FakeTransportTests(unittest.TestCase):
    def create_probe(self, transport, *, p4=None, runtime=30):
        return probe_mod.ReadOnlyProbe(transport,probe_mod.ProbeConfig(runtime_s=runtime),p4_exists=lambda _:bool(p4 and p4[0]),disk_percent=lambda:63.0)

    def test_three_tx0_samples_capture_delta_and_no_net_claim(self):
        transport=FakeTransport()
        p=self.create_probe(transport)
        records=p.run(ready())
        samples=[r for r in records if r.get("kind")=="block_candidate"]
        self.assertEqual(len(samples),3)
        self.assertTrue(all(s["tx0"]["eligible_start_block_tx0"] for s in samples))
        self.assertTrue(all(s["state_delta_status"]=="DELTA_OBSERVED" for s in samples))
        self.assertTrue(all(s["parent_state_root"] for s in samples))
        self.assertTrue(all(s["reorg_status"]=="CANONICAL_ANCESTRY_HASH_STABLE" for s in samples))
        self.assertFalse(any(m=="debug_traceBlockByHash" for m,_,_ in transport.calls))
        summary=next(r for r in records if r.get("kind")=="run_summary")
        self.assertEqual(summary["chain_id"],4663)
        self.assertFalse(summary["net_early_asserted"])
        self.assertFalse(summary["head_health_asserted"])
        self.assertTrue(all(timeout<=2.0 for _,_,timeout in transport.calls))

    def test_empty_trace_is_gap_not_no_delta(self):
        records=self.create_probe(FakeTransport(trace_empty=True)).run(ready())
        samples=[r for r in records if r.get("kind")=="block_candidate"]
        self.assertTrue(samples)
        self.assertTrue(all(s["state_delta_status"]=="TRACE_GAP_EMPTY_OR_UNSUPPORTED" for s in samples))

    def test_p4_after_one_request_stops_without_retry(self):
        flag=[False]
        def set_flag(call_count):
            if call_count==1:flag[0]=True
        t=FakeTransport(p4_hook=set_flag)
        records=self.create_probe(t,p4=flag).run(ready())
        self.assertEqual(len(t.calls),1)
        stop=records[-1]
        self.assertEqual(stop["reason"],"P4_WINDOW_PRESENT")
        self.assertEqual(stop["retry_count"],0)

    def test_rpc_error_is_not_retried(self):
        t=FakeTransport(error_at=1)
        records=self.create_probe(t).run(ready())
        self.assertEqual(len(t.calls),1)
        self.assertEqual(records[-1]["reason"],"RPC_ERROR_NO_RETRY")

    def test_wrong_chain_and_wrong_ready_host_do_not_trace(self):
        t=FakeTransport(chain_id="0xa4b1")
        records=self.create_probe(t).run(ready())
        self.assertEqual(records[-1]["reason"],"CHAIN_ID_MISMATCH")
        self.assertFalse(any(m=="debug_traceTransaction" for m,_,_ in t.calls))
        t2=FakeTransport()
        e=ready();e["collector_start"]["feed_host"]="arb1"
        records=self.create_probe(t2).run(e)
        self.assertEqual(records[-1]["reason"],"OBSERVER_FEED_HOST_UNKNOWN_OR_MISMATCH")
        self.assertEqual(t2.calls,[])

    def test_startblock_tuple_checks_type_position_and_u64(self):
        tx=make_block(100)["transactions"][0]
        self.assertTrue(probe_mod.classify_start_tx0(tx,100)["eligible_start_block_tx0"])
        bad=dict(tx);bad["transactionIndex"]="0x1"
        self.assertFalse(probe_mod.classify_start_tx0(bad,100)["eligible_start_block_tx0"])
        bad=dict(tx);bad["input"]="0x"+probe_mod.START_BLOCK_SELECTOR+format(0,"064x")+format(1<<64,"064x")+format(100,"064x")+format(1,"064x")
        self.assertFalse(probe_mod.classify_start_tx0(bad,100)["eligible_start_block_tx0"])

    def test_full_block_trace_method_is_blocked(self):
        transport=FakeTransport()
        with self.assertRaises(probe_mod.ProbeStop):
            probe_mod.HttpJsonRpc("http://127.0.0.1:8547").call("debug_traceBlockByHash",[h(100),{}],2.0)
        self.assertEqual(transport.calls,[])

if __name__=="__main__":
    unittest.main(verbosity=2)
