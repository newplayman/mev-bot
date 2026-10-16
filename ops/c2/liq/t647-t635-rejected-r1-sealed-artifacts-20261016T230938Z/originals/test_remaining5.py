#!/usr/bin/env python3
"""Offline tests. Python and Node socket creation/connect are denied in-process."""
import ast
import contextlib
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
import unittest
from unittest import mock

# Install before importing the reader. No network-capable fixture server is used.
def denied_socket(*args, **kwargs):
    raise AssertionError("OFFLINE_SOCKET_DENIED")

socket.socket = denied_socket
socket.create_connection = denied_socket
socket.socketpair = denied_socket
socket.getaddrinfo = denied_socket
import remaining5_reader as r

ROOT = Path(__file__).resolve().parent

JS_HARNESS = r'''
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const deny = () => { throw Error('OFFLINE_SOCKET_DENIED'); };
require('net').Socket.prototype.connect = deny;
require('net').connect = deny; require('net').createConnection = deny;
require('tls').connect = deny; require('dgram').createSocket = deny;
require('http').request = deny; require('http').get = deny;
require('https').request = deny; require('https').get = deny; global.fetch = deny;
const source = fs.readFileSync(process.argv[1], 'utf8');
const token = '0x0bd7d308f8e1639fab988df18a8011f41eacad73';
const other = '0x1111111111111111111111111111111111111111';
const impl = '0xc6b81b429797e0f555440b70cd99e032d7ae947e';
const word = x => '0x' + BigInt(x).toString(16).padStart(64,'0');
const buf = x => Buffer.from(x.replace(/^0x/,''), 'hex');
const state = new Map();
const db = {getState: (a,k) => buf(state.get('0x'+Buffer.from(a).toString('hex')+':0x'+Buffer.from(k).toString('hex')) || word(0))};
function set(a,k,v) {state.set(a+':'+word(k), word(v));}
function tracer() {
 state.clear();
 return vm.runInNewContext(source, {toHex: v => '0x'+Buffer.from(v).toString('hex'), toWord:buf, toAddress:buf}, {timeout:1000});
}
function log(op, stack=[], options={}) {
 let address = options.address || token, depth = options.depth === undefined ? 1 : options.depth;
 let memory = options.memory || Buffer.alloc(64);
 return {getError:()=>undefined, getDepth:()=>depth, getPC:()=>options.pc || 0,
   contract:{getAddress:()=>buf(address),getCaller:()=>buf(other),getInput:()=>options.input || Buffer.from('a9059cbb','hex')},
   op:{toString:()=>op}, stack:{length:()=>stack.length,peek:i=>({toString:base=>BigInt(stack[i]).toString(base)})},
   memory:{length:()=>memory.length,slice:(a,b)=>{assert(b<=memory.length);assert(b-a<=64);return memory.subarray(a,b);}}};
}
function frame(type,to,input=Buffer.from('a9059cbb','hex')) {return {getType:()=>type,getTo:()=>buf(to),getFrom:()=>buf(token),getInput:()=>input};}
function result(t,error) {return t.result({error},db);}
function events(t,kind) {return t.events.filter(x=>x.kind===kind);}
function errorLog(error) {return new Proxy({getError:()=>error},{get:(o,k)=>{if(k!=='getError') throw Error('UNSAFE_FAULT_FIELD_'+String(k));return o[k];}});}
const checks = [], metrics = [];
function check(name,fn) {fn();checks.push(name);}
check('SSTORE_proposed_completed_and_final_distinct',()=>{
 let t=tracer(), big=(1n<<240n)+123n;set(token,3,9);
 t.step(log('SSTORE',[3,big]),db);
 assert.equal(events(t,'operation')[0].before,word(9));assert.equal(events(t,'operation')[0].proposed,word(big));
 assert.equal(events(t,'completion').length,0);
 set(token,3,big);t.step(log('STOP',[],{pc:1}),db);
 assert.equal(events(t,'completion')[0].actual,word(big));
 set(token,3,9);let out=result(t,'execution reverted');
 assert.equal(out.frames[0].rollback,'REVERTED');assert.equal(events(t,'final_state')[0].actual,word(9));
 assert.equal(events(t,'operation')[0].slotMeaning,'UNKNOWN');
 assert.equal(out.unknownObserved,false);assert.equal(out.coverage,'RAW_OBSERVABLES_ONLY');
});
check('DELEGATECALL_proxy_storage_code_separate_no_double_transfer',()=>{
 let t=tracer(); t.step(log('CALL',[],{address:other}),db);
 t.enter(frame('CALL',token));t.step(log('DELEGATECALL',[],{depth:2}),db);
 t.enter(frame('DELEGATECALL',impl));set(token,7,45);
 t.step(log('SLOAD',[7],{depth:3}),db);t.step(log('STOP',[45],{depth:3,pc:1}),db);
 t.exit({getError:()=>undefined});t.exit({getError:()=>undefined});let out=result(t);
 assert.equal(events(t,'operation').length,1);assert.equal(events(t,'operation')[0].storage,token);
 assert.equal(events(t,'operation')[0].codeTarget,impl);assert.equal(events(t,'completion')[0].actual,word(45));
 assert.equal(out.frames[2].storage,token);assert.equal(out.frames[2].type,'DELEGATECALL');
 assert(!JSON.stringify(out).includes('transferCount'));
});
check('fault_OOG_and_error_step_never_read_unreliable_fields',()=>{
 for(let mode of ['fault','step']) {
  let t=tracer();t.step(log('SSTORE',[2,99]),db);t[mode](errorLog('out of gas'),db);
  result(t);assert(events(t,'completion').every(x=>x.completion==='UNKNOWN'));
  assert(events(t,'completion').every(x=>x.actual===undefined));
 }
});
check('child_and_ancestor_revert_propagation',()=>{
 let t=tracer();t.step(log('CALL',[],{address:other}),db);t.enter(frame('CALL',token));
 t.step(log('CALL',[],{depth:2}),db);t.enter(frame('CALL',other));t.step(log('STOP',[],{address:other,depth:3}),db);
 t.exit({getError:()=>undefined});t.exit({getError:()=> 'execution reverted'});let o=result(t);
 assert.equal(o.frames[2].exit,'RETURNED');assert.equal(o.frames[2].rollback,'REVERTED');
 t=tracer();t.step(log('CALL',[],{address:other}),db);t.enter(frame('CALL',token));
 t.step(log('STOP',[],{depth:2}),db);t.exit({getError:()=>undefined});o=result(t,'root reverted');
 assert(o.frames.every(f=>f.rollback==='REVERTED'));
});
check('SSTORE_no_next_step_exit_and_mismatched_next_context_unknown',()=>{
 for(let variant of ['end','pc','depth','value']) {
  let t=tracer();t.step(log('SSTORE',[1,4]),db);
  if(variant==='pc')t.step(log('STOP',[],{pc:2}),db);
  if(variant==='depth')t.step(log('STOP',[],{pc:1,depth:2}),db);
  if(variant==='value') {set(token,1,3);t.step(log('STOP',[],{pc:1}),db);}
  result(t);assert(events(t,'completion').every(x=>x.completion==='UNKNOWN'));
 }
 let t=tracer();t.step(log('CALL',[],{address:other}),db);t.enter(frame('CALL',token));
 t.step(log('SSTORE',[2,4],{depth:2}),db);t.exit({getError:()=>undefined});result(t);
 assert.equal(events(t,'completion')[0].reason,'exit_without_next_step');
});
check('KECCAK64_preimage_and_actual_result_only_after_completion',()=>{
 let t=tracer(), memory=Buffer.alloc(96,0x42);t.step(log('KECCAK256',[32,64],{memory}),db);
 assert.equal(events(t,'operation')[0].preimage,'0x'+'42'.repeat(64));assert.equal(events(t,'completion').length,0);
 t.step(log('STOP',[0xabcdefn],{pc:1,memory}),db);
 assert.equal(events(t,'completion')[0].actual,word(0xabcdef));
 assert.equal(events(t,'operation')[0].relation,'UNKNOWN');
});
check('KECCAK_memory_boundary_extension_non64_and_huge_offset_unknown',()=>{
 for(let [offset,size,len] of [[1,64,64],[0,63,64],[65520,64,65584],[1n<<200n,64,64]]) {
  let t=tracer();t.step(log('KECCAK256',[offset,size],{memory:Buffer.alloc(len)}),db);
  let e=events(t,'operation')[0];assert.equal(e.preimage,'UNKNOWN');assert.equal(t.pending,null);
 }
 let t=tracer();t.step(log('KECCAK256',[65472,64],{memory:Buffer.alloc(65536,1)}),db);
 assert.equal(events(t,'operation')[0].preimage.length,130);
});
check('wrong_preimage_key_unknown_slot_never_balance_label',()=>{
 let t=tracer(), mem=Buffer.concat([buf(word(0xdead)),buf(word(999999))]);
 t.step(log('SHA3',[0,64],{memory:mem}),db);t.step(log('SLOAD',[12345],{pc:1,memory:mem}),db);
 t.step(log('STOP',[0],{pc:2}),db);let o=result(t);
 assert(events(t,'operation').every(e=>e.slotMeaning==='UNKNOWN'));
 assert.equal(events(t,'operation')[0].firstWord,word(0xdead));
 assert(!JSON.stringify(o).includes('balanceSlot'));
});
check('missing_context_and_reused_log_values_copied',()=>{
 let t=tracer(), l=log('SLOAD',[1]);l.contract.getAddress=()=>{throw Error('missing');};t.step(l,db);let o=result(t);
 assert.equal(o.errorSeen,true);assert.equal(events(t,'operation').length,0);
 t=tracer();l=log('SLOAD',[1]);t.step(l,db);l.contract.getAddress=()=>buf(other);l.getDepth=()=>99;
 assert.equal(events(t,'operation')[0].storage,token);assert.equal(events(t,'operation')[0].depth,1);
});
check('event_frame_depth_slot_and_byte_caps_incremental',()=>{
 let eventTracer=tracer();for(let i=0;i<5000;i++)eventTracer.step(log('KECCAK256',[1,64],{memory:Buffer.alloc(64)}),db);
 assert(eventTracer.truncated);assert(eventTracer.events.length<=160);
 let countTracer=tracer();for(let i=0;i<5000;i++)countTracer.fault(errorLog('x'),db);
 assert(countTracer.truncated);assert.equal(countTracer.events.length,160);assert(countTracer.used<88000);
 let frameTracer=tracer();frameTracer.step(log('STOP'),db);
 for(let i=0;i<5000;i++){frameTracer.enter(frame('CALL',token));frameTracer.exit({getError:()=>undefined});}
 assert(frameTracer.truncated);assert(frameTracer.frames.length<=96);
 let depthTracer=tracer();depthTracer.step(log('STOP'),db);for(let i=0;i<1000;i++)depthTracer.enter(frame('CALL',token));
 assert(depthTracer.truncated);assert(depthTracer.active.length<=64);
 let slotTracer=tracer();for(let i=0;i<100;i++){slotTracer.step(log('SLOAD',[i],{pc:2*i}),db);slotTracer.step(log('STOP',[0],{pc:2*i+1}),db);}
 assert(slotTracer.truncated);assert(slotTracer.slots.length<=32);
 let byteTracer=tracer();byteTracer.limits.retainedBytes=1000;byteTracer.step(log('SLOAD',[1]),db);assert(byteTracer.truncated);
 for(let t of [eventTracer,countTracer,frameTracer,depthTracer,slotTracer,byteTracer]){
  let o=result(t);let bytes=Buffer.byteLength(JSON.stringify({jsonrpc:'2.0',id:6313,result:o}),'utf8');
  assert(bytes<=131072);assert(t.used<=t.limits.retainedBytes);assert(o.truncated);assert.equal(o.coverage,'UNKNOWN');
  assert.equal(o.finalStateCoverage,'UNKNOWN');metrics.push({case:'cap',events:t.events.length,frames:t.frames.length,charged:t.used,envelopeUTF8:bytes});
 }
});
check('long_calldata_nonASCII_error_ASCII_UTF8_and_bounded_envelope',()=>{
 let frozenInput=buf(JSON.parse(fs.readFileSync(process.argv[2],'utf8')).params[0].data);
 let full=tracer();full.step(log('STOP',[],{input:frozenInput}),db);let fullOut=result(full);
 assert.equal(frozenInput.length,1220);assert.equal(fullOut.frames[0].input.capture,'OBSERVED');assert.equal(fullOut.unknownObserved,false);
 let t=tracer();t.step(log('SSTORE',[1,2],{input:Buffer.alloc(400000,255)}),db);
 let o=result(t,'坏'.repeat(100000));let text=JSON.stringify({jsonrpc:'2.0',id:6313,result:o});
 assert.equal(o.frames[0].input.capture,'UNKNOWN_TRUNCATED');assert(o.frames[0].input.hex.length<=3074);
 assert(o.rootError.length<=128);assert.equal(o.rootErrorCapture,'UNKNOWN_TRUNCATED');assert.equal(o.unknownObserved,true);assert.equal(o.coverage,'UNKNOWN');assert([...text].every(c=>c.charCodeAt(0)<128));assert.equal(Buffer.byteLength(text),text.length);assert(text.length<131072);
 metrics.push({case:'long_input_unicode_error',envelopeUTF8:Buffer.byteLength(text),ASCII:text.length,rootErrorCapture:o.rootErrorCapture});
 t=tracer();t.step(log('STOP'),db);o=result(t,'短错误');assert.equal(o.rootErrorCapture,'UNKNOWN_LOSSY');
 t=tracer();t.step(log('STOP'),db);t.enter(frame('CALL',token));t.step(log('STOP',[],{depth:2}),db);
 t.exit({getError:()=> 'x'.repeat(10000)});o=result(t);assert.equal(o.frames[1].errorCapture,'UNKNOWN_TRUNCATED');
 t=tracer();t.fault(errorLog('坏错误'),db);o=result(t);assert.equal(events(t,'fault')[0].errorCapture,'UNKNOWN_LOSSY');
});
check('socket_interceptor_active',()=>{assert.throws(()=>require('net').connect(8547,'192.168.3.111'),/OFFLINE_SOCKET_DENIED/);});
console.log(JSON.stringify({runtime:process.version,kind:'OFFICIAL_API_SHIM_NOT_GETH_NOT_RH_SUPPORT',checks,metrics,passed:checks.length}));
'''


class MemorySocket:
    def __init__(self, raw): self.raw = raw
    def makefile(self, *args, **kwargs): return io.BytesIO(self.raw)


def real_response(body, declared=None, status=200, chunked=False):
    headers = b"Transfer-Encoding: chunked\r\n" if chunked else b"Content-Length: " + str(len(body) if declared is None else declared).encode() + b"\r\n"
    wire = b"HTTP/1.1 " + str(status).encode() + b" OK\r\n" + headers + b"\r\n" + body
    response = http.client.HTTPResponse(MemorySocket(wire))
    response.begin()
    return response


class FakeConnection:
    def __init__(self, response, failure=None): self.response = response; self.failure = failure; self.calls = []; self.closed = False
    def request(self, method, path, body, headers):
        self.calls.append((method, path, body, headers))
        if self.failure == "request": raise OSError("fixture request failed")
    def getresponse(self):
        if self.failure == "headers": raise OSError("fixture headers failed")
        return self.response
    def close(self): self.closed = True


class FixtureTransport:
    def __init__(self, fail_order=None, transform=None): self.calls = []; self.timing = []; self.fail_order = fail_order; self.transform = transform
    def __call__(self, body, limit):
        q = json.loads(body); order = len(self.calls) + 1; self.calls.append(q)
        now = int(time.time())
        results = {1:hex(r.EXPECTED_CHAIN_ID),2:{"number":hex(r.N+20),"timestamp":hex(now)},3:False,
                   4:{"version":"T635_RAW_STORAGE_V1","qualification":"UNKNOWN","truncated":False,"errorSeen":False,"unknownObserved":False,"rootError":"","rootErrorCapture":"OBSERVED","finalStateCoverage":"OBSERVED_RETAINED_SLOTS_ONLY","coverage":"RAW_OBSERVABLES_ONLY","events":[],"frames":[]},
                   5:{"number":hex(r.N),"hash":r.N_HASH}}
        obj = {"jsonrpc":"2.0","id":q["id"],"result":results[order]}
        if self.transform: self.transform(order,obj)
        self.timing = []
        if order == self.fail_order:
            connection = FakeConnection(real_response(b'X'*45,declared=62))
        else: connection = FakeConnection(real_response(r.canonical(obj)))
        return r.perform_http_exchange(connection, body, limit, self.timing)


class TestTracer(unittest.TestCase):
    def test_actual_js_body_node_official_api_shim(self):
        completed = subprocess.run(["node", "-e", JS_HARNESS, str(ROOT / "token_storage_tracer.js"), str(ROOT / "inputs/original-request.json")], capture_output=True, text=True, timeout=30)
        suffix = str(time.time_ns())
        r.write_exclusive(ROOT / "test-evidence" / ("node-" + suffix + "-stdout.txt"), completed.stdout.encode())
        r.write_exclusive(ROOT / "test-evidence" / ("node-" + suffix + "-stderr.txt"), completed.stderr.encode())
        r.write_exclusive(ROOT / "test-evidence" / ("node-" + suffix + "-rc.txt"), str(completed.returncode).encode())
        self.assertEqual(completed.returncode,0,completed.stderr[:4000])
        self.assertEqual(json.loads(completed.stdout)["passed"],12)


class TestTransport(unittest.TestCase):
    def test_real_HTTPResponse_62_declared_45_actual_EOF(self):
        body = b'X'*45; response = real_response(body,declared=62)
        self.assertIsInstance(response,http.client.HTTPResponse)
        with self.assertRaises(r.TransportReadError) as caught:
            r.read_bounded_response(response,100)
        self.assertEqual(caught.exception.partial,body)
        self.assertEqual(caught.exception.reason,"content_length_eof_mismatch")

    def test_read_cap_no_plus_one_unknown_eof_and_exact_content_length(self):
        response = real_response(b"12345678",declared=8)
        self.assertEqual(r.read_bounded_response(response,8),(200,b"12345678",True))
        with self.assertRaises(r.TransportReadError) as caught:
            r.read_bounded_response(real_response(b"abcdef",declared=6),5)
        self.assertEqual(caught.exception.partial,b"")
        response = real_response(b"8\r\n12345678\r\n0\r\n\r\n",chunked=True)
        seen = []; original = response.read1
        response.read1 = lambda n: (seen.append(n) or original(n))
        with self.assertRaises(r.TransportReadError) as caught: r.read_bounded_response(response,8)
        self.assertEqual(seen,[8]);self.assertEqual(caught.exception.partial,b"12345678")
        self.assertEqual(caught.exception.reason,"hard_cap_reached_completion_unknown")

    def test_shared_transport_function_samples_call_boundaries_and_error(self):
        timeline=[]; connection=FakeConnection(real_response(b"{}"))
        result=r.perform_http_exchange(connection,b"fixture",100,timeline)
        self.assertEqual(result,(200,b"{}",True));self.assertEqual(connection.calls[0][:2],("POST","/"))
        self.assertEqual([x["stage"] for x in timeline],["send_attempt","request_complete","headers_complete","body_complete"])
        self.assertGreaterEqual(r.check_timing(timeline)["client_elapsed_ns"],0)
        for stage in ["request","headers","EOF"]:
            connection=FakeConnection(real_response(b"X"*45,declared=62),failure=stage)
            timeline=[]
            with self.assertRaises(Exception): r.perform_http_exchange(connection,b"fixture",100,timeline)
            self.assertEqual(timeline[0]["stage"],"send_attempt");self.assertEqual(timeline[-1]["stage"],"error");self.assertTrue(connection.closed)
            with self.assertRaises(r.Stop):r.check_timing(timeline)

    def test_connection_close_error_sampled_preserves_received_partial(self):
        for declared in [2,62]:
            connection=FakeConnection(real_response(b"{}",declared=declared));timeline=[]
            connection.close=lambda:(_ for _ in ()).throw(OSError("close"))
            with self.assertRaises(r.TransportReadError) as caught:
                r.perform_http_exchange(connection,b"fixture",100,timeline)
            self.assertEqual(caught.exception.partial,b"{}")
            self.assertEqual(timeline[-1]["stage"],"error");self.assertEqual(timeline[-1]["reason"],"connection_close_error")

    def test_UTC_rollback_missing_mono_never_green(self):
        timeline=[{"stage":s,"monotonic_ns":i,"utc_ns":i} for i,s in enumerate(["send_attempt","request_complete","headers_complete","body_complete"])]
        timeline[2]["utc_ns"]=-1
        with self.assertRaisesRegex(r.Stop,"rollback"):r.check_timing(timeline)
        timeline[2]["utc_ns"]=2;timeline[2]["monotonic_ns"]=None
        with self.assertRaisesRegex(r.Stop,"missing"):r.check_timing(timeline)


class TestReader(unittest.TestCase):
    def fixture(self):
        root=Path(tempfile.mkdtemp(prefix="t635-",dir=os.environ["TMPDIR"]))
        carry=root/"carry.jsonl";carry.write_bytes((ROOT/"inputs/carry.jsonl").read_bytes())
        lock=root/"carry.lock";lock.write_bytes(b"")
        return root,carry,lock

    def execute(self,transport):
        root,carry,lock=self.fixture()
        result=r.execute_fixture(r.load_plan(),root/"output",carry,lock,transport,sleep_fn=lambda delay:None)
        return result,root,carry

    def test_fixed_five_requests_inner_tx_bytes_and_hash_state_anchor(self):
        plan=r.load_plan();self.assertEqual([p["id"] for p in plan],list(range(6310,6315)))
        q=json.loads(plan[3]["body"]);old=(ROOT/"inputs/original-request.json").read_bytes()
        old_tx=old[old.index(b'[{')+1:old.index(b'},',old.index(b'[{')+1)+1]
        self.assertIn(old_tx,plan[3]["body"]);self.assertEqual(q["params"][1],{"blockHash":r.N_HASH})
        self.assertEqual(set(q["params"][2]),{"tracer","timeout"});self.assertEqual(q["params"][2]["timeout"],"5s")
        self.assertEqual(q["params"][0],json.loads(old)["params"][0]);self.assertEqual(len(bytes.fromhex(q["params"][0]["data"][2:])),1220)
        calldata=bytes.fromhex(q["params"][0]["data"][2:])
        self.assertEqual(hashlib.sha256(calldata).hexdigest(),'670c96f49982736b74797aa36bb71f7f9a1781713a9b9c7f0b146a66d2b94fb9')
        self.assertEqual(int.from_bytes(calldata[4+128:4+160],'big'),36598387595494)
        self.assertEqual(q["params"][0]["data"][2+2*(4+32+32):2+2*(4+32+64)][24:],"0bd7d308f8e1639fab988df18a8011f41eacad73")

    def test_frozen27_plus5_32_then_plus1_refused_no_resume(self):
        result,root,carry=self.execute(FixtureTransport());state=r.read_carry(carry)
        self.assertEqual(state["diagnostic_attempts"],32);self.assertEqual(state["counters"]["logical"],6314)
        with self.assertRaisesRegex(r.Stop,"per_diagnostic"):r.check_budget(state,0,1)
        with self.assertRaisesRegex(r.Stop,"no_resume"):r.require_frozen_start(carry)
        self.assertTrue(all(len(ref["timing"])==4 for ref in result["refs"]))
        self.assertEqual(state["rows"],65)

    def test_attempt_failure_partial_retained_counted_and_not_retried(self):
        root,carry,lock=self.fixture();transport=FixtureTransport(fail_order=4)
        with self.assertRaisesRegex(r.Stop,"transport_error"):
            r.execute_fixture(r.load_plan(),root/"output",carry,lock,transport,sleep_fn=lambda delay:None)
        self.assertEqual(len(transport.calls),4);state=r.read_carry(carry);self.assertEqual(state["diagnostic_attempts"],31)
        records=[json.loads(x) for x in carry.read_text().splitlines()]
        self.assertEqual(records[-1]["response_bytes"],45);self.assertFalse(records[-1]["completion_known"])
        self.assertEqual(records[-1]["timing"][-1]["stage"],"error")
        self.assertEqual(next((root/"output/raw/responses").glob("*-6313-*.json")).read_bytes(),b"X"*45)
        again=FixtureTransport()
        with self.assertRaisesRegex(r.Stop,"no_resume"):
            r.execute_fixture(r.load_plan(),root/"again",carry,lock,again)
        self.assertEqual(len(again.calls),0)

    def test_health_ID_header_hash_RPC_error_stop_no_fallback(self):
        cases=[(1,lambda o:o.update(id=999)),(1,lambda o:o.update(result="0x1")),
               (2,lambda o:o["result"].update(number=hex(r.N))),
               (2,lambda o:o["result"].update(timestamp=hex(int(time.time())-90))),
               (3,lambda o:o.update(result={})),(4,lambda o:o.update(error={"code":-1,"message":"unsupported"})),
               (4,lambda o:o["result"].update(truncated=True)),
               (4,lambda o:o["result"].update(unknownObserved=True)),
               (5,lambda o:o["result"].update(hash="0x"+"0"*64)),(5,lambda o:o["result"].update(number=hex(r.N+1)))]
        for order,mutate in cases:
            transport=FixtureTransport(transform=lambda n,o:mutate(o) if n==order else None)
            with self.assertRaises(r.Stop):self.execute(transport)
            self.assertEqual(len(transport.calls),max(3,order) if order in (1,2) and transport.calls[0]["id"]==6310 and len(transport.calls)!=1 else order)

    def test_role_order_ID_body_pins(self):
        root,carry,lock=self.fixture();idx=json.loads((ROOT/"REQUEST-INDEX.json").read_bytes())
        for key,value in [("role","wrong"),("order",9),("id",1),("sha256","0"*64),("body_bytes",1)]:
            altered=json.loads(json.dumps(idx));altered["requests"][0][key]=value
            path=root/(key+".json");raw=r.canonical(altered);path.write_bytes(raw)
            with mock.patch.object(r,"INDEX_SHA256",r.sha(raw)):
                with self.assertRaisesRegex(r.Stop,"index_mismatch"):r.load_plan(path,ROOT)

    def test_cumulative_cap_before_raw_write_no_cap_plus_one(self):
        state={"counters":{"logical":24999,"raw_seq":1,"payload_bytes":r.TOTAL_BYTE_CAP-1},"diagnostic_attempts":27}
        with self.assertRaisesRegex(r.Stop,"cumulative"):r.check_budget(state,0,1)
        state["counters"]["payload_bytes"]=0;state["counters"]["logical"]=25000
        with self.assertRaisesRegex(r.Stop,"historical"):r.check_budget(state,0,1)
        root,carry,lock=self.fixture()
        class TooLarge:
            timing=[]
            def __call__(self,body,limit):return 200,b"X"*(limit+1),True
        with self.assertRaisesRegex(r.Stop,"no_raw_write"):
            r.execute_fixture(r.load_plan(),root/"output",carry,lock,TooLarge())
        self.assertFalse((root/"output/raw/responses").exists())
        with self.assertRaisesRegex(r.Stop,"incomplete_no_retry"):r.read_carry(carry)

    def test_O_EXCL_hashchain_and_changed_diag_cannot_reset(self):
        root,carry,lock=self.fixture();path=root/"exclusive";r.write_exclusive(path,b"first")
        with self.assertRaises(FileExistsError):r.write_exclusive(path,b"second")
        self.assertEqual(path.read_bytes(),b"first")
        records=[json.loads(line) for line in carry.read_text().splitlines()];records[1]["diagnostic_id"]="OTHER"
        carry.write_bytes(b"\n".join(r.canonical(x) for x in records)+b"\n")
        with self.assertRaisesRegex(r.Stop,"no_resume"):r.require_frozen_start(carry)
        with self.assertRaisesRegex(r.Stop,"hash_mismatch"):r.read_carry(carry)

    def test_default_preflight_and_formal_phase_gate_no_socket(self):
        with self.assertRaisesRegex(AssertionError,"OFFLINE_SOCKET_DENIED"):socket.create_connection(("192.168.3.111",8547))
        out=io.StringIO()
        with contextlib.redirect_stdout(out):rc=r.main([])
        self.assertEqual(rc,0);self.assertFalse(json.loads(out.getvalue())["network_used"])
        with self.assertRaisesRegex(r.Stop,"FORMAL_RUN_BLOCKED"):r.formal_phase_gate()

    def test_new_approval_binding_source_request_fingerprints_and_formal_paths(self):
        contract=r.approval_contract();draft={"approved":False,"scope":r.APPROVAL_SCOPE,"issuer":"T1_PENDING","contract":contract,"contract_sha256":r.sha(r.canonical(contract))}
        r.validate_approval_binding(draft)
        self.assertFalse(draft["approved"])
        for key in ["scope","diagnostic_id","reader_sha256","tracer_sha256","trace_request_sha256","carry_sha256","carry_tail","diagnostic_after_max","shared_lock","N_hash","request_count","requests"]:
            bad=json.loads(json.dumps(draft));bad["contract"][key]="MISMATCH"
            with self.assertRaisesRegex(r.Stop,"contract_mismatch"):r.validate_approval_binding(bad)
        bad=dict(draft);bad["contract_sha256"]="0"*64
        with self.assertRaisesRegex(r.Stop,"fingerprint_mismatch"):r.validate_approval_binding(bad)
        args=[r.PROPOSED_REMOTE_OUTPUT,r.SHARED_CARRY,r.SHARED_LOCK,Path('/data2/liq-research-scope/approvals/T635-pending.json')]
        r.validate_formal_paths(*args) # pure string validation; no path is created or opened
        for index,badpath in [(0,'/data2/liq-t600-source143-trace-20261016T204000Z'),(0,'relative'),(0,'/data2/fixture-test'),(1,str(ROOT/'inputs/carry.jsonl')),(2,'/data2/other.lock'),(3,'/data2/liq-research-scope/approvals/T600-old.json')]:
            altered=list(args);altered[index]=Path(badpath)
            with self.assertRaises(r.Stop):r.validate_formal_paths(*altered)

    def test_HTTP_status_failure_stop_and_five_rps_spacing(self):
        class HTTPError(FixtureTransport):
            def __call__(self,body,limit):
                status,raw,complete=super().__call__(body,limit)
                return 503,raw,complete
        transport=HTTPError()
        with self.assertRaisesRegex(r.Stop,'http_status_503'):self.execute(transport)
        self.assertEqual(len(transport.calls),1)
        root,carry,lock=self.fixture();delays=[]
        with mock.patch.object(r.time,'monotonic',return_value=100):
            r.execute_fixture(r.load_plan(),root/'output',carry,lock,FixtureTransport(),sleep_fn=delays.append)
        self.assertEqual(delays,[.2,.2,.2,.2])

    def test_mechanical_baseline_reuse_and_read_loop_identity(self):
        pin=json.loads((ROOT/"inputs/baseline-source-pin.json").read_bytes())
        baseline=Path(pin["path"]).read_text();current=(ROOT/"remaining5_reader.py").read_text()
        self.assertEqual(hashlib.sha256(baseline.encode()).hexdigest(),pin["sha256"])
        def chunks(source):
            lines=source.splitlines(True)
            return {n.name:"".join(lines[n.lineno-1:n.end_lineno]) for n in ast.parse(source).body if isinstance(n,(ast.FunctionDef,ast.ClassDef))}
        old,new=chunks(baseline),chunks(current)
        for symbol in pin["copied_ast_symbols"]:self.assertEqual(old[symbol],new[symbol])
        original=old["HTTPTransport"];start=original.index("            declared=r.length");end=original.index("        finally:",start)
        import textwrap
        self.assertEqual(textwrap.dedent(original[start:end]).strip(),textwrap.dedent(new["read_bounded_response"].split("\n",1)[1]).strip())


if __name__ == "__main__": unittest.main(verbosity=2)
