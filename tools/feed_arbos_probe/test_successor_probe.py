import importlib.util
import pathlib
import sys
import unittest
import json
import os
import signal
import time

SCRIPT = pathlib.Path(__file__).with_name("successor_probe.py")
spec = importlib.util.spec_from_file_location("successor_probe", SCRIPT)
mod = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = mod
spec.loader.exec_module(mod)
import probe as base_probe


def h(n):
    return "0x" + format(n, "064x")


class Clock:
    def __init__(self): self.now = 0.0; self.ns = 1000
    def mono(self): return self.now
    def sleep(self, seconds): self.now += seconds
    def mono_ns(self): self.ns += 10; return self.ns
    def wall_ns(self): return 1700000000000000000 + self.ns


def make_block(number, transactions=None):
    tx0_hash, ordinary_hash = h(1001 + number), h(2001 + number)
    words = [0, 0x123, number, 1]
    data = "0x" + base_probe.START_BLOCK_SELECTOR + "".join(format(w, "064x") for w in words)
    tx0 = {"hash": tx0_hash, "type": "0x6a", "transactionIndex": "0x0",
           "from": "0x00000000000000000000000000000000000a4b05", "to": "0x00000000000000000000000000000000000a4b05", "input": data}
    ordinary = {"hash": ordinary_hash, "type": "0x2", "transactionIndex": "0x1",
                "from": "0x00000000000000000000000000000000000000aa", "to": "0x00000000000000000000000000000000000000bb", "input": "0x1234"}
    return {"number": hex(number), "hash": h(number), "parentHash": h(number - 1), "stateRoot": h(5000 + number),
            "transactions": transactions if transactions is not None else [tx0, ordinary]}


def ready_event():
    return {"schema":"feed_shadow_live.event.v1","kind":"observed","clock_domain":"host_monotonic",
            "received_mono_ns":100,"collector_start":{"feed_host":base_probe.EXPECTED_FEED_HOST},
            "collector":{"kind":"channels_ready","mono_ns":99},
            "observer_health":{"status":"active","channels":["feed","8548logs"],"sequence":1}}


class FakeTransport:
    def __init__(self, *, chain_id="0x1237", error_method=None, no_progress=False, skip_after_first=False):
        self.calls=[]; self.chain_id=chain_id; self.error_method=error_method; self.no_progress=no_progress
        self.skip_after_first=skip_after_first
        self.blocks={100: make_block(100, []), 101: make_block(101), 102: make_block(102), 103: make_block(103)}
        self.latest_count=0
        self.slot="0x" + "00"*31 + "01"
        self.account="0x00000000000000000000000000000000000000cc"
    def call(self, method, params, timeout_s):
        self.calls.append((method, params, timeout_s))
        if self.error_method == method: raise OSError("fake RPC failure")
        if method == "web3_clientVersion": return "nitro/fake"
        if method == "eth_chainId": return self.chain_id
        if method == "eth_getBlockByNumber":
            if params[0] == "latest":
                self.latest_count += 1
                if self.no_progress or self.latest_count == 1: return self.blocks[100]
                if self.skip_after_first and self.latest_count >= 3: return self.blocks[103]
                return self.blocks[101]
            return self.blocks[int(params[0], 16)]
        if method == "eth_getBlockByHash":
            return next(b for b in self.blocks.values() if b["hash"] == params[0])
        if method == "eth_getTransactionReceipt":
            block = next(b for b in self.blocks.values() if b["transactions"] and b["transactions"][0]["hash"] == params[0])
            return {"transactionHash": params[0], "blockHash": block["hash"], "blockNumber": block["number"],
                    "transactionIndex": "0x0", "status": "0x1", "logs": []}
        if method == "debug_traceTransaction":
            if params[1]["tracerConfig"]["diffMode"]:
                return {"pre": {self.account: {"storage": {self.slot: "0x0"}}},
                        "post": {self.account: {"storage": {self.slot: "0x2"}}}}
            return {self.account: {"storage": {self.slot: "0x2"}, "balance": "0x1"}}
        if method == "eth_getProof":
            return {"address": params[0], "accountProof": ["0x1234"], "nonce": "0x0", "balance": "0x0",
                    "codeHash": h(0), "storageHash": h(0), "storageProof": []}
        raise AssertionError("unexpected method " + method)


class SuccessorProbeTests(unittest.TestCase):
    def create(self, transport, *, p4=False, observer=None, max_blocks=1):
        clock=Clock()
        probe=mod.SuccessorProbe(transport, mod.SuccessorConfig(max_blocks=max_blocks),
            p4_exists=lambda _: p4, disk_percent=lambda: 63.0,
            observer_check=observer or (lambda: None), mono_ns=clock.mono_ns, wall_ns=clock.wall_ns,
            mono=clock.mono, sleep=clock.sleep)
        return probe, clock

    def test_bound_successor_overlap_is_touch_only_and_absence_unknown(self):
        t=FakeTransport(); p,_=self.create(t)
        rows=p.run(ready_event())
        candidate=next(r for r in rows if r.get("kind")=="successor_candidate")
        self.assertEqual(candidate["status"], "POSTHOC_TRACE_ANALYSIS")
        self.assertEqual(candidate["ordinary_tx"]["block_array_index"], 1)
        self.assertEqual(candidate["overlap_check"][0]["touch_status"], "PRESTATE_TOUCH_OVERLAP")
        self.assertTrue(candidate["overlap_check"][0]["equals_tx0_post_value"])
        self.assertFalse(candidate["overlap_check"][0]["read_proven"])
        self.assertFalse(candidate["head_health_asserted"])
        self.assertEqual(candidate["account_absence_semantics"].split(";")[0], "UNKNOWN")
        self.assertTrue(all(x["account_exists"] is None and x["zero_values_are_not_absence_evidence"] for x in candidate["sender_target_parent_proofs"]))
        traces=[c for c in t.calls if c[0]=="debug_traceTransaction"]
        self.assertEqual([c[1][1]["tracerConfig"]["diffMode"] for c in traces], [True, False])
        self.assertTrue(all(c[1][1]["timeout"] == "1s" for c in traces))
        self.assertTrue(all(c[2] <= 2.0 for c in t.calls))
        summary=next(r for r in rows if r.get("kind")=="run_summary")
        self.assertFalse(summary["net_early_asserted"])
        self.assertFalse(summary["head_health_asserted"])
        proof_calls=[c for c in t.calls if c[0]=="eth_getProof"]
        self.assertTrue(all(c[1][2]=={"blockHash": h(100), "requireCanonical": True} for c in proof_calls))
        overlap_slot=candidate["overlap_check"][0]["slot"]
        self.assertTrue(any(overlap_slot in c[1][1] for c in proof_calls))

    def test_account_proof_zero_tuple_never_means_absent(self):
        proof=mod.SuccessorProbe._proof_summary("0x00000000000000000000000000000000000000aa", [],
            {"address":"0x00000000000000000000000000000000000000aa", "accountProof":["0x"],
             "nonce":"0x0","balance":"0x0","codeHash":h(0),"storageHash":h(0)}, h(100))
        self.assertIsNone(proof["account_exists"])
        self.assertTrue(proof["zero_values_are_not_absence_evidence"])
        self.assertEqual(proof["proof_cryptographic_validation"], "NOT_PERFORMED")

    def test_p4_present_stops_before_first_rpc(self):
        t=FakeTransport(); p,_=self.create(t,p4=True)
        rows=p.run(ready_event())
        self.assertEqual(t.calls, [])
        self.assertEqual(rows[-1]["reason"], "P4_WINDOW_PRESENT")

    def test_observer_stop_during_rpc_sequence_prevents_next_rpc(self):
        t=FakeTransport(); checks=[0]
        def check():
            checks[0]+=1
            if checks[0] == 4: raise mod.ProbeStop("OBSERVER_HEALTH_STOPPED")
        p,_=self.create(t,observer=check)
        rows=p.run(ready_event())
        self.assertEqual(rows[-1]["reason"], "OBSERVER_HEALTH_STOPPED")
        self.assertLessEqual(len(t.calls), 2)

    def test_wrong_chain_stops_before_traces(self):
        t=FakeTransport(chain_id="0xa4b1"); p,_=self.create(t)
        rows=p.run(ready_event())
        self.assertEqual(rows[-1]["reason"], "CHAIN_ID_MISMATCH")
        self.assertFalse(any(x[0] == "debug_traceTransaction" for x in t.calls))

    def test_getproof_rpc_error_is_single_attempt_and_leaves_no_absence_claim(self):
        t=FakeTransport(error_method="eth_getProof"); p,_=self.create(t)
        rows=p.run(ready_event())
        self.assertEqual(rows[-1]["reason"], "RPC_ERROR_NO_RETRY")
        self.assertEqual(sum(x[0] == "eth_getProof" for x in t.calls), 1)
        self.assertFalse(any(r.get("kind")=="successor_candidate" for r in rows))

    def test_rpc_error_still_runs_post_response_guard_without_retry(self):
        t=FakeTransport(error_method="web3_clientVersion"); checks=[0]
        def check():
            checks[0]+=1
            if checks[0] == 3: raise mod.ProbeStop("OBSERVER_HEALTH_STOPPED")
        p,_=self.create(t,observer=check)
        rows=p.run(ready_event())
        self.assertEqual(len(t.calls), 1)
        rpc=next(r for r in rows if r.get("kind")=="rpc")
        self.assertEqual(rpc["transport_status"], "ERROR_NO_RETRY")
        self.assertEqual(rpc["post_gate_stop"], "OBSERVER_HEALTH_STOPPED")
        self.assertEqual(rows[-1]["reason"], "OBSERVER_HEALTH_STOPPED")

    def test_no_head_progress_does_not_infer_freshness_from_timestamp(self):
        t=FakeTransport(no_progress=True); p,_=self.create(t)
        rows=p.run(ready_event())
        self.assertEqual(rows[-1]["reason"], "HEAD_PROGRESS_NOT_OBSERVED_WITHIN_BOUND")
        self.assertFalse(any(x[0] == "debug_traceTransaction" for x in t.calls))

    def test_forward_head_gap_does_not_hide_later_parent_checked_candidate(self):
        t=FakeTransport(skip_after_first=True); p,_=self.create(t, max_blocks=2)
        rows=p.run(ready_event())
        candidates=[r for r in rows if r.get("kind")=="successor_candidate"]
        self.assertEqual([r["block_number"] for r in candidates], [101,103])
        self.assertEqual(candidates[0]["status"], "POSTHOC_TRACE_ANALYSIS")
        self.assertEqual(candidates[1]["status"], "POSTHOC_TRACE_ANALYSIS")
        self.assertEqual(candidates[1]["parent_header"]["number"], "0x66")
        self.assertEqual(candidates[1]["latest_progress_anchor"]["height_delta"], 2)
        self.assertFalse(candidates[1]["latest_progress_anchor"]["parent_linked"])
        summary=next(r for r in rows if r.get("kind")=="run_summary")
        self.assertEqual(summary["candidate_count"], 2)
        self.assertFalse(summary["head_health_asserted"])

    def test_missing_tx0_or_ordinary_is_not_fabricated(self):
        t=FakeTransport(); block=t.blocks[101]
        block["transactions"]=[block["transactions"][0]]
        p,_=self.create(t)
        rows=p.run(ready_event())
        candidate=next(r for r in rows if r.get("kind")=="successor_candidate")
        self.assertEqual(candidate["status"], "NO_ORDINARY_SIGNED_TX_AFTER_TX0")
        self.assertEqual(candidate["write_readset_overlap"], "UNKNOWN")
        self.assertFalse(any(x[0] in {"eth_getProof", "debug_traceTransaction"} for x in t.calls))

    def test_first_ordinary_with_missing_sender_does_not_skip_to_later_tx(self):
        t=FakeTransport(); block=t.blocks[101]
        broken=dict(block["transactions"][1]); broken.pop("from")
        later=dict(block["transactions"][1]); later["hash"]=h(2002); later["transactionIndex"]="0x2"
        block["transactions"]=[block["transactions"][0], broken, later]
        p,_=self.create(t)
        rows=p.run(ready_event())
        self.assertEqual(rows[-1]["reason"], "ORDINARY_TX_SENDER_MISSING_OR_INVALID")
        self.assertFalse(any(x[0]=="debug_traceTransaction" for x in t.calls))

    def test_http_transport_allowlist_and_loopback(self):
        transport=mod.SuccessorHttpJsonRpc("http://127.0.0.1:8547")
        with self.assertRaises(ValueError): mod.SuccessorHttpJsonRpc("http://example.com:8547")
        with self.assertRaises(mod.ProbeStop): transport.call("eth_sendRawTransaction", ["0x"], 1)

    def test_absolute_deadline_interrupts_slow_stream_and_restores_alarm_state(self):
        transport=mod.SuccessorHttpJsonRpc("http://127.0.0.1:8547")
        prior_handler=signal.getsignal(signal.SIGALRM)
        prior_timer=signal.getitimer(signal.ITIMER_REAL)
        def sentinel(_signum, _frame): pass
        class SlowResponse:
            def __enter__(self): return self
            def __exit__(self, *_args): return False
            def read(self, _limit): time.sleep(0.4); return b"{}"
        original=mod.urllib.request.urlopen
        try:
            signal.signal(signal.SIGALRM, sentinel)
            signal.setitimer(signal.ITIMER_REAL, 5.0)
            mod.urllib.request.urlopen=lambda *_args, **_kwargs: SlowResponse()
            began=time.monotonic()
            with self.assertRaises(mod.ProbeStop) as ctx:
                transport.call("web3_clientVersion", [], 0.05)
            elapsed=time.monotonic()-began
            self.assertEqual(ctx.exception.reason, "RPC_ABSOLUTE_DEADLINE")
            self.assertLess(elapsed, 0.3)
            self.assertIs(signal.getsignal(signal.SIGALRM), sentinel)
            restored=signal.getitimer(signal.ITIMER_REAL)
            self.assertGreater(restored[0], 4.0)
            self.assertLessEqual(restored[0], 5.0)
        finally:
            mod.urllib.request.urlopen=original
            signal.setitimer(signal.ITIMER_REAL, prior_timer[0], prior_timer[1])
            signal.signal(signal.SIGALRM, prior_handler)

    def test_supervisor_pipe_eof_or_inactive_stops_health_gate(self):
        read_fd, write_fd=os.pipe()
        try:
            control=mod.ObserverControl(read_fd)
            ready={"schema":"feed_shadow_live.event.v1","kind":"observed","clock_domain":"host_monotonic",
                   "received_mono_ns":time.monotonic_ns(),"collector_start":{"feed_host":base_probe.EXPECTED_FEED_HOST},
                   "collector":{"kind":"channels_ready","mono_ns":99},
                   "observer_health":{"status":"active","channels":["feed","8548logs"],"sequence":1}}
            os.write(write_fd, json.dumps(ready).encode()+b"\n")
            control.wait_ready(time.monotonic()+1)
            os.write(write_fd, json.dumps({"kind":"observer_health","status":"stopped","sequence":2,"reason":"collector_exit"}).encode()+b"\n")
            with self.assertRaises(mod.ProbeStop) as ctx: control.check()
            self.assertEqual(ctx.exception.reason, "OBSERVER_HEALTH_STOPPED")
        finally:
            os.close(read_fd); os.close(write_fd)

    def test_supervisor_heartbeat_stale_stops_before_rpc(self):
        read_fd, write_fd=os.pipe()
        try:
            control=mod.ObserverControl(read_fd)
            control.active=True
            control.last_heartbeat_mono=time.monotonic()-mod.OBSERVER_HEARTBEAT_MAX_AGE_S-1
            with self.assertRaises(mod.ProbeStop) as ctx: control.check()
            self.assertEqual(ctx.exception.reason, "OBSERVER_HEARTBEAT_STALE")
        finally:
            os.close(read_fd); os.close(write_fd)

if __name__ == "__main__": unittest.main(verbosity=2)
