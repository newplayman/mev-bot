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
FIXTURE_ROOT = Path(os.environ.get("T653_FIXTURE_ROOT", ROOT)).resolve()
TEST_EVIDENCE_ROOT = Path(os.environ.get("TMPDIR", "/tmp")) / "t653-test-evidence"
REAL_TRACE = Path("/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t632-t600-approved-frozen27-once-20261016T220346Z/originals/raw/responses/5685-6308-debug_traceCall.json")
T668_FAILED_TRACE = ROOT / "fixtures/t668-5690-6313-debug_traceCall.json"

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
function frame(type,to,input=Buffer.from('a9059cbb','hex'),output=Buffer.alloc(0)) {return {getType:()=>type,getTo:()=>buf(to),getFrom:()=>buf(token),getInput:()=>input,getOutput:()=>output};}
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
 assert.equal(events(t,'operation').length,1);assert.equal(t.frames[events(t,'operation')[0].frame].storage,token);
 assert.equal(t.frames[events(t,'operation')[0].frame].codeTarget,impl);assert.equal(events(t,'completion')[0].actual,word(45));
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
check('balanceOf_getOutput_exact32_error_short_long_delegate_and_rollback',()=>{
 const selector=Buffer.from('70a08231'+'0'.repeat(64),'hex'),word32=Buffer.alloc(32,0x2a),long=new Proxy({length:33},{get:(o,k)=>k==='length'?33:(()=>{throw Error('long_output_bytes_must_not_be_read')})()});
 function sample(type,out,error,rootError) {let x=tracer();x.enter(frame('CALL',token));x.enter(frame(type,type==='DELEGATECALL'?impl:token,selector));x.exit({getError:()=>error,getOutput:()=>out});return result(x,rootError).frames[1];}
 let ok=sample('STATICCALL',word32,undefined);assert.deepEqual(ok.balanceOfReturn,{status:'OBSERVED_32B',bytes:32,output:'0x'+'2a'.repeat(32),evidence:'FRAME_RESULT_GET_OUTPUT'});
 let errored=tracer();errored.enter(frame('CALL',token));errored.enter(frame('STATICCALL',token,selector));let errorFrame={getError:()=> 'execution reverted',getOutput:()=>{throw Error('output_must_not_be_read_on_error');}};errored.exit(errorFrame);let errorRet=result(errored).frames[1].balanceOfReturn;assert.equal(errorRet.status,'UNKNOWN');assert.equal(errorRet.bytes,null);
 assert.equal(sample('STATICCALL',Buffer.alloc(31),undefined).balanceOfReturn.status,'UNKNOWN');
 let large=sample('STATICCALL',long,undefined).balanceOfReturn;assert.equal(large.bytes,33);assert.equal(large.output,null);
 let d=tracer();d.enter(frame('CALL',token));d.enter(frame('DELEGATECALL',impl,selector));d.exit({getError:()=>undefined,getOutput:()=>{throw Error('delegate_must_not_be_double_counted');}});let dr=result(d).frames[1];assert.equal(dr.storage,token);assert.equal(dr.balanceOfReturn.status,'UNKNOWN_DELEGATE_ASSOCIATED');
 let rb=tracer();rb.enter(frame('CALL',token));rb.enter(frame('STATICCALL',token,selector));rb.exit({getError:()=>undefined,getOutput:()=>word32});let rr=result(rb,'root reverted').frames[1];assert.equal(rr.rollback,'REVERTED');assert.equal(rr.balanceOfReturn.status,'UNKNOWN');assert.equal(rr.balanceOfReturn.output,null);
 let faulted=tracer();faulted.enter(frame('CALL',token));faulted.enter(frame('STATICCALL',token,selector));faulted.exit({getError:()=>undefined,getOutput:()=>word32});faulted.fault(errorLog('ancestor fault'),db);let fr=result(faulted).frames[1];assert.equal(fr.rollback,'UNKNOWN');assert.equal(fr.balanceOfReturn.status,'UNKNOWN');assert.equal(fr.balanceOfReturn.output,null);
 let foreign=tracer();foreign.enter(frame('CALL',other));foreign.enter(frame('STATICCALL',other,selector));foreign.exit({getError:()=>undefined,getOutput:()=>word32});assert.equal(result(foreign).frames[1].balanceOfReturn,undefined);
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
 assert.equal(t.frames[events(t,'operation')[0].frame].storage,token);assert.equal(t.frames[events(t,'operation')[0].frame].depth,1);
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
 t=tracer();t.step(log('STOP'),db);o=result(t,'<>&');assert.equal(o.rootErrorCapture,'UNKNOWN_LOSSY');assert.equal(o.rootError,'???');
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
                   4:{"version":"T640_RAW_STORAGE_V2","qualification":"UNKNOWN","truncated":False,"errorSeen":False,"unknownObserved":False,"rootError":"","rootErrorCapture":"OBSERVED","finalStateCoverage":"OBSERVED_RETAINED_SLOTS_ONLY","coverage":"RAW_OBSERVABLES_ONLY","events":[],"frames":[]},
                   5:{"number":hex(r.N),"hash":r.N_HASH}}
        obj = {"jsonrpc":"2.0","id":q["id"],"result":results[order]}
        if self.transform: self.transform(order,obj)
        self.timing = []
        if order == self.fail_order:
            connection = FakeConnection(real_response(b'X'*45,declared=62))
        else: connection = FakeConnection(real_response(r.canonical(obj)))
        return r.perform_http_exchange(connection, body, limit, self.timing)


class TestTracer(unittest.TestCase):
    def test_T669_real_re2_failure_fixture_and_hex_boundaries(self):
        failed=json.loads(T668_FAILED_TRACE.read_bytes())
        errors=[e["reason"] for e in failed["result"]["events"] if e.get("kind")=="diagnostic"]
        self.assertEqual(len(errors),160)
        self.assertTrue(all("^0x[0-9a-f]{2440}$" in e and "Invalid regular expression (re2)" in e for e in errors))
        node=r'''const fs=require('fs'),vm=require('vm'),assert=require('assert');const deny=()=>{throw Error('OFFLINE_SOCKET_DENIED')};require('net').Socket.prototype.connect=deny;require('net').connect=deny;require('net').createConnection=deny;require('tls').connect=deny;require('dgram').createSocket=deny;require('http').request=deny;require('http').get=deny;require('https').request=deny;require('https').get=deny;global.fetch=deny;const s=fs.readFileSync(process.argv[1],'utf8');const ctx={toHex:v=>'0x'+Buffer.from(v).toString('hex'),toWord:()=>{},toAddress:()=>{}};const t=vm.runInNewContext(s,ctx);let checks=0;function ok(name,fn){fn();checks++;}function rejects(name,fn){assert.throws(fn,/invalid_hex/);checks++;}for(const n of [1220,1348,1536]){const b=Buffer.alloc(n,0xab), h='0x'+b.toString('hex');ok('valid_'+n,()=>assert.strictEqual(t.hex(b,n),h));rejects('short_'+n,()=>t.hex(Buffer.alloc(n-1,0xab),n));rejects('long_'+n,()=>t.hex(Buffer.alloc(n+1,0xab),n));const original=ctx.toHex;ctx.toHex=()=> '0x'+String.fromCharCode(255)+'a'.repeat(2*n-1);rejects('nonascii_'+n,()=>t.hex(b,n));ctx.toHex=()=> '0X'+'A'.repeat(2*n);ok('normalized_case_and_prefix_'+n,()=>assert.strictEqual(t.hex(b,n),'0x'+'a'.repeat(2*n)));ctx.toHex=()=> '0x'+'g'.repeat(2*n);rejects('bad_hex_'+n,()=>t.hex(b,n));ctx.toHex=()=> 'zz'+'a'.repeat(2*n);rejects('bad_prefix_'+n,()=>t.hex(b,n));ctx.toHex=original;}for(const n of [0,20,32,64])ok('small_'+n,()=>assert.strictEqual(t.hex(Buffer.alloc(n,0xcd),n),'0x'+'cd'.repeat(n)));const exact=t.input(Buffer.alloc(1536,0xab));assert.equal(exact.bytes,1536);assert.equal(exact.hex.length,3074);assert.equal(exact.capture,'OBSERVED');checks++;const over=t.input(Buffer.alloc(1537,0xab));assert.equal(over.bytes,1537);assert.equal(over.hex.length,3074);assert.equal(over.capture,'UNKNOWN_TRUNCATED');checks++;console.log(JSON.stringify({passed:checks,actualFailureFixture:T668_FAILED_TRACE_SHA}));'''.replace('T668_FAILED_TRACE_SHA',json.dumps(hashlib.sha256(T668_FAILED_TRACE.read_bytes()).hexdigest()))
        p=subprocess.run(["node","-e",node,str(ROOT/"token_storage_tracer.js")],capture_output=True,text=True,timeout=30)
        self.assertEqual(p.returncode,0,p.stderr[:2000]);self.assertEqual(json.loads(p.stdout)["passed"],27)

    def test_actual_js_body_node_official_api_shim(self):
        completed = subprocess.run(["node", "-e", JS_HARNESS, str(ROOT / "token_storage_tracer.js"), str(FIXTURE_ROOT / "inputs/original-request.json")], capture_output=True, text=True, timeout=30)
        suffix = str(time.time_ns())
        r.write_exclusive(TEST_EVIDENCE_ROOT / ("node-" + suffix + "-stdout.txt"), completed.stdout.encode())
        r.write_exclusive(TEST_EVIDENCE_ROOT / ("node-" + suffix + "-stderr.txt"), completed.stderr.encode())
        r.write_exclusive(TEST_EVIDENCE_ROOT / ("node-" + suffix + "-rc.txt"), str(completed.returncode).encode())
        self.assertEqual(completed.returncode,0,completed.stderr[:4000])
        self.assertEqual(json.loads(completed.stdout)["passed"],13)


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
        root=Path(tempfile.mkdtemp(prefix="t640-",dir=os.environ["TMPDIR"]))
        carry=root/"carry.jsonl";carry.write_bytes((FIXTURE_ROOT/"inputs/carry.jsonl").read_bytes())
        lock=root/"carry.lock";lock.write_bytes(b"")
        return root,carry,lock

    def execute(self,transport):
        root,carry,lock=self.fixture()
        result=r.execute_fixture(r.load_plan(),root/"output",carry,lock,transport,sleep_fn=lambda delay:None)
        self.assertFalse(result["network_used"]);self.assertEqual(result["network_attempt_state"],"OFFLINE_FIXTURE")
        return result,root,carry

    def test_fixed_five_requests_inner_tx_bytes_and_hash_state_anchor(self):
        plan=r.load_plan();self.assertEqual([p["id"] for p in plan],list(range(6310,6315)))
        q=json.loads(plan[3]["body"]);old=(FIXTURE_ROOT/"inputs/original-request.json").read_bytes()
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
        end=result["carry_end"]
        for field in ("rows","diagnostic_attempts","counters","last_sha256"):
            self.assertEqual(end[field],state[field],field)

    def test_attempt_failure_partial_retained_counted_and_not_retried(self):
        root,carry,lock=self.fixture();transport=FixtureTransport(fail_order=4)
        with self.assertRaisesRegex(r.Stop,"transport_error"):
            r.execute_fixture(r.load_plan(),root/"output",carry,lock,transport,sleep_fn=lambda delay:None)
        self.assertEqual(len(transport.calls),4);state=r.read_carry(carry);self.assertEqual(state["diagnostic_attempts"],31)
        records=[json.loads(x) for x in carry.read_text().splitlines()]
        self.assertEqual(records[-1]["response_bytes"],45);self.assertFalse(records[-1]["completion_known"])
        self.assertEqual(records[-1]["timing"][-1]["stage"],"error")
        self.assertTrue(r.LAST_EXECUTION["transport_invoked"]);self.assertEqual(r.LAST_EXECUTION["mode"],"OFFLINE_FIXTURE")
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
        root,carry,lock=self.fixture();idx=json.loads((FIXTURE_ROOT/"REQUEST-INDEX.json").read_bytes())
        for key,value in [("role","wrong"),("order",9),("id",1),("sha256","0"*64),("body_bytes",1)]:
            altered=json.loads(json.dumps(idx));altered["requests"][0][key]=value
            path=root/(key+".json");raw=r.canonical(altered);path.write_bytes(raw)
            with mock.patch.object(r,"INDEX_SHA256",r.sha(raw)):
                with self.assertRaisesRegex(r.Stop,"index_mismatch"):r.load_plan(path,FIXTURE_ROOT)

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
        err=io.StringIO()
        with contextlib.redirect_stderr(err):rc=r.main(["--run"])
        self.assertEqual(rc,2);rejected=json.loads(err.getvalue());self.assertFalse(rejected["network_used"]);self.assertFalse(rejected["transport_invoked"])
        self.assertEqual(r.select_mode(False,False),'preflight')
        self.assertEqual(r.select_mode(False,True),'preflight')
        self.assertEqual(r.select_mode(True,False),'run') # pure mode value, never invokes run
        with self.assertRaisesRegex(r.Stop,'select_exactly_one_mode'):r.select_mode(True,True)

    def test_formal_exception_report_preserves_attempt_unknown_and_carry(self):
        root,carry,lock=self.fixture();out=io.StringIO();err=io.StringIO()
        def fail_after_attempt(_):
            r.LAST_EXECUTION.update(mode="FORMAL_RUN",transport_invoked=True,carry_path=str(carry))
            raise r.Stop("trace_response_failed")
        with mock.patch.object(r,"run_authorized",side_effect=fail_after_attempt),contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
            rc=r.main(["--run"])
        self.assertEqual(rc,2);report=json.loads(err.getvalue());self.assertEqual(report["reason"],"trace_response_failed")
        self.assertEqual(report["network_used"],"UNKNOWN");self.assertTrue(report["transport_invoked"])
        self.assertEqual(report["network_attempt_state"],"UNKNOWN_AFTER_TRANSPORT_INVOCATION")
        self.assertEqual(report["carry_path"],str(carry));self.assertEqual(report["carry_end"]["diagnostic_attempts"],27)

    def test_new_approval_binding_source_request_fingerprints_and_formal_paths(self):
        contract=r.approval_contract();draft={"approved":False,"scope":r.APPROVAL_SCOPE,"issuer":"T1_PENDING","contract":contract,"contract_sha256":r.sha(r.canonical(contract))}
        r.validate_approval_binding(draft)
        self.assertFalse(draft["approved"])
        for key in ["scope","diagnostic_id","reader_sha256","tracer_sha256","trace_request_sha256","carry_sha256","carry_tail","diagnostic_after_max","shared_lock","N_hash","request_count","requests"]:
            bad=json.loads(json.dumps(draft));bad["contract"][key]="MISMATCH"
            with self.assertRaisesRegex(r.Stop,"contract_mismatch"):r.validate_approval_binding(bad)
        bad=dict(draft);bad["contract_sha256"]="0"*64
        with self.assertRaisesRegex(r.Stop,"fingerprint_mismatch"):r.validate_approval_binding(bad)
        args=[r.PROPOSED_REMOTE_OUTPUT,r.SHARED_CARRY,r.SHARED_LOCK,r.APPROVAL_PATH]
        r.validate_formal_paths(*args) # pure string validation; no path is created or opened
        for index,badpath in [(0,'/data2/liq-t600-source143-trace-20261016T204000Z'),(0,'relative'),(0,'/data2/fixture-test'),(1,str(FIXTURE_ROOT/'inputs/carry.jsonl')),(2,'/data2/other.lock'),(3,'/data2/liq-research-scope/approvals/T600-old.json')]:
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
        pin=json.loads((FIXTURE_ROOT/"inputs/baseline-source-pin.json").read_bytes())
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


REAL_TREE_HARNESS = JS_HARNESS.split("const checks = []", 1)[0] + r"""
const crypto = require('crypto');
const raw = fs.readFileSync(process.argv[2]);
assert.equal(crypto.createHash('sha256').update(raw).digest('hex'),'914329a6014b4de0d064b28cb9aa930917fdfa23e40d780f5f15a5b8b30d6631');
const tree = JSON.parse(raw).result;
const typeCounts = {}, rows = [], stackMap = [];
let enters=0, exits=0, steps=0, totalInput=0, t=tracer(), pressureDone=false, pressureIterations=0, pressureStart=null;
const pressure=process.argv[3]==='pressure';
function frameFromRaw(n) {return {getType:()=>n.type,getFrom:()=>buf(n.from),getTo:()=>buf(n.to),getInput:()=>buf(n.input || '0x'),getOutput:()=>Buffer.alloc(32,0x2a)};}
function replay(n,parent,storage,caller,depth,path) {
 typeCounts[n.type]=(typeCounts[n.type]||0)+1;
 const input=buf(n.input || '0x');totalInput+=input.length;
 if(parent) {t.enter(frameFromRaw(n));enters++;}
 const hasStep=n.to.toLowerCase()!=='0x0000000000000000000000000000000000000064';
 if(hasStep) {
  const l=log('STOP',[],{address:storage,depth,input});l.contract.getCaller=()=>buf(caller);t.step(l,db);steps++;
 }
 rows.push({path,type:n.type,from:n.from,to:n.to,storage,caller:hasStep?caller:'UNKNOWN',inputBytes:input.length,treeDepth:depth,stepDepth:hasStep?depth:null});
 if(pressure && rows.length===61 && !pressureDone) {
  pressureDone=true;pressureStart={frames:t.frames.length,events:t.events.length,actualFrameUTF8:Buffer.byteLength(JSON.stringify(t.frames)),reserved:t.used,peakReserved:t.peakUsed};
  for(let attempt=0;attempt<1000 && !t.halted;attempt++) {
   const pc=100+4*attempt, value=BigInt(attempt+1), memory=Buffer.alloc(64,0x55);
   const a=log('SSTORE',[1,value],{address:storage,depth,input,pc});a.contract.getCaller=()=>buf(caller);t.step(a,db);set(storage,1,value);
   const b=log('STOP',[],{address:storage,depth,input,pc:pc+1});b.contract.getCaller=()=>buf(caller);t.step(b,db);
   const c=log('KECCAK256',[0,64],{address:storage,depth,input,memory,pc:pc+2});c.contract.getCaller=()=>buf(caller);t.step(c,db);
   const d=log('STOP',[0x55n],{address:storage,depth,input,memory,pc:pc+3});d.contract.getCaller=()=>buf(caller);t.step(d,db);
   pressureIterations++;
  }
 }

 for(let i=0;i<(n.calls||[]).length;i++) {
  const c=n.calls[i],delegated=c.type==='DELEGATECALL'||c.type==='CALLCODE';
  // Geth callframe.from is the opcode's calling context address, not msg.sender.
  assert.equal(c.from.toLowerCase(),storage);
  replay(c,n,delegated?storage:c.to.toLowerCase(),c.type==='DELEGATECALL'?caller:storage,depth+1,path+'/calls/'+i);
 }
 if(parent) {t.exit({getError:()=>n.error,getOutput:()=>Buffer.alloc(32,0x2a)});exits++;}
}
replay(tree,null,tree.to.toLowerCase(),tree.from.toLowerCase(),1,'/result');
const o=t.result({type:tree.type,error:tree.error},db);
const envelope=JSON.stringify({jsonrpc:'2.0',id:6313,result:o});
let delegateStorageAssertions=0;
assert.equal(o.frames.length,61);
for(let i=0;i<rows.length;i++) {
 const expected=rows[i],actual=o.frames[i];
 assert.equal(actual.from,expected.from);assert.equal(actual.storage,expected.storage);assert.equal(actual.codeTarget,expected.to);assert.equal(actual.caller,expected.caller);assert.equal(actual.input.bytes,expected.inputBytes);
 if(expected.type==='DELEGATECALL') {assert.notEqual(actual.from,actual.caller);delegateStorageAssertions++;}
}
assert.equal(delegateStorageAssertions,19);
const observedBalanceReturns=o.frames.filter(f=>f.balanceOfReturn&&f.balanceOfReturn.status==='OBSERVED_32B').length;
const delegateBalanceContexts=o.frames.filter(f=>f.balanceOfReturn&&f.balanceOfReturn.evidence==='STORAGE_CONTEXT_ONLY').length;
if(pressure) assert.equal(observedBalanceReturns,0); else assert(observedBalanceReturns>0);
assert(delegateBalanceContexts>0);
assert.equal(parseInt(o.byteAccounting.actualEnvelopeUTF8,16),Buffer.byteLength(envelope));
assert.equal(o.retainedBudgetCharged,Buffer.byteLength(envelope));
assert(Buffer.byteLength(envelope)<=88000);assert(t.peakUsed<=88000);
console.log(JSON.stringify({kind:'REAL_CALLTRACER_TREE_WITH_SYNTHETIC_GETOUTPUT_FIXTURE_NO_OPCODE_EVIDENCE',enters,exits,steps,sourceFrames:rows.length,typeCounts,totalInputBytes:totalInput,retainedFrames:o.frames.length,observedBalanceReturns,delegateBalanceContexts,halted:t.halted,truncated:o.truncated,unknownObserved:o.unknownObserved,actualFrameUTF8:Buffer.byteLength(JSON.stringify(o.frames)),envelopeUTF8:Buffer.byteLength(envelope),charged:o.retainedBudgetCharged,budgetRemaining:o.limits.retainedBytes-o.retainedBudgetCharged,peakReservedEnvelope:t.peakUsed,peakReservedRemaining:o.limits.retainedBytes-t.peakUsed,delegateStorageAssertions,retainedEvents:o.events.length,pressureDone,pressureIterations,pressureStart,coverage:o.coverage,rows,result:o}));
"""


class TestRealTree(unittest.TestCase):
    def test_real61_root_step_and60_nested_enter_exit_capacity(self):
        p=subprocess.run(['node','-e',REAL_TREE_HARNESS,str(ROOT/'token_storage_tracer.js'),str(REAL_TRACE)],capture_output=True,text=True,timeout=30)
        suffix=str(time.time_ns());prefix=TEST_EVIDENCE_ROOT/('real61-'+suffix)
        for kind,data in [('stdout.txt',p.stdout.encode()),('stderr.txt',p.stderr.encode()),('rc.txt',str(p.returncode).encode())]:r.write_exclusive(Path(str(prefix)+'-'+kind),data)
        self.assertEqual(p.returncode,0,p.stderr[:4000]);v=json.loads(p.stdout)
        self.assertEqual(v['sourceFrames'],61);self.assertEqual(v['enters'],60);self.assertEqual(v['exits'],60);self.assertEqual(v['steps'],60)
        self.assertEqual(v['typeCounts'],{'CALL':18,'STATICCALL':24,'DELEGATECALL':19})
        self.assertEqual(v['retainedFrames'],61);self.assertFalse(v['halted']);self.assertFalse(v['truncated']);self.assertFalse(v['unknownObserved'])


class TestRealTreePressure(unittest.TestCase):
    def test_real61_with_bounded_injected_storage_KECCAK_pressure(self):
        cmd=['node','-e',REAL_TREE_HARNESS,str(ROOT/'token_storage_tracer.js'),str(REAL_TRACE),'pressure']
        p=subprocess.run(cmd,capture_output=True,text=True,timeout=30);suffix=str(time.time_ns())
        for kind,data in [('stdout.txt',p.stdout.encode()),('stderr.txt',p.stderr.encode()),('rc.txt',str(p.returncode).encode())]:r.write_exclusive(TEST_EVIDENCE_ROOT/('real61-pressure-'+suffix+'-'+kind),data)
        self.assertEqual(p.returncode,0,p.stderr[:4000]);v=json.loads(p.stdout)
        self.assertTrue(v['pressureDone']);self.assertTrue(v['halted']);self.assertTrue(v['truncated']);self.assertEqual(v['coverage'],'UNKNOWN')
        self.assertEqual(v['pressureStart']['frames'],61);self.assertEqual(v['pressureStart']['events'],0)
        self.assertEqual(v['delegateStorageAssertions'],19);self.assertLessEqual(v['retainedEvents'],160)


class TestFormalWiring(unittest.TestCase):
    """Only unittest patching injects fake authorization/transport. No production bypass flag."""
    fixture = TestReader.fixture

    def setup_formal(self):
        root,carry,lock=self.fixture()
        return root,carry,lock,{
            'PROPOSED_REMOTE_OUTPUT':root/'formal-output','SHARED_CARRY':carry,
            'SHARED_LOCK':lock,'APPROVAL_PATH':root/'T640-approval.json'}

    def lock_is_held(self,lock):
        import fcntl
        with lock.open('r+b') as probe:
            with self.assertRaises(BlockingIOError):fcntl.flock(probe.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)

    def run_mock_formal(self,transport,mutate=None):
        root,carry,lock,constants=self.setup_formal();sequence=[]
        def boundary(fresh=False):
            sequence.append('boundary_locked' if fresh else 'boundary_prelock')
            if fresh:self.lock_is_held(lock)
        def factory():
            sequence.append('transport_constructed');self.lock_is_held(lock)
            self.assertEqual(sequence.count('approval_TEST_INJECTION_NOT_T1'),2)
            return transport
        def approve(expected):sequence.append('approval_TEST_INJECTION_NOT_T1');return {'TEST_ONLY':'NO_T1_APPROVAL_CREATED'}
        if mutate:mutate(root,carry,constants)
        with mock.patch.multiple(r,**constants),mock.patch.object(r,'validate_approval',side_effect=approve),mock.patch.object(r,'check_current_boundary',side_effect=boundary),mock.patch.object(r,'HTTPTransport',side_effect=factory),mock.patch.object(r.time,'sleep',return_value=None):
            result=r.run_authorized('0'*64)
        self.assertEqual(sequence[:5],['approval_TEST_INJECTION_NOT_T1','boundary_prelock','approval_TEST_INJECTION_NOT_T1','boundary_locked','transport_constructed'])
        return result,root,carry,sequence

    def test_formal_fixed_entry_mock_authority_reaches_exact_five_under_same_flock(self):
        transport=FixtureTransport();result,root,carry,sequence=self.run_mock_formal(transport)
        self.assertEqual(len(transport.calls),5);self.assertEqual(result['mode'],'FORMAL_RUN')
        self.assertTrue(result['transport_invoked']);self.assertEqual(result['network_used'],'UNKNOWN')
        self.assertEqual(result['network_attempt_state'],'UNKNOWN_AFTER_TRANSPORT_INVOCATION')
        self.assertEqual(result['network_bytes_sent'],'UNKNOWN')
        self.assertEqual(r.read_carry(carry)['diagnostic_attempts'],32)
        r.write_exclusive(TEST_EVIDENCE_ROOT/('formal-wiring-'+str(time.time_ns())+'.json'),r.canonical({'kind':'FORMAL_WIRING_UNITTEST_INJECTION_NOT_T1_OR_NETWORK','mocked_components':['validate_approval','check_current_boundary','HTTPTransport_constructor','PROPOSED_REMOTE_OUTPUT/SHARED_CARRY/SHARED_LOCK/APPROVAL_PATH_constants','time.sleep_attribute'],'real_components':['load_plan','validate_formal_paths_against_patched_constants','check_regular_path_for_lock','flock_and_inode_check','require_frozen_start','capacity_checks','execute_locked','per_attempt_caps_and_hashchain','shared_exchange_call_sites_and_real_HTTPResponse','response_ID_health_trace_and_N_header_checks'],'separate_actual_boundary_tests':['TestActualLocalBoundary','TestFormalWiring.test_actual_authorization_validator_missing_wrong_file_SHA_and_unapproved_reject','TestFormalWiring.test_fixed_T629_proof_and_T630_known_facts_no_global_writer_or_P4_probe'],'sequence':sequence,'ids':[q['id'] for q in transport.calls],'carry':r.read_carry(carry)}))

    def test_actual_authorization_validator_missing_wrong_file_SHA_and_unapproved_reject(self):
        contract=r.approval_contract();draft={'schema':'T640_REMAINING5_APPROVAL/v1','approved':False,'scope':r.APPROVAL_SCOPE,'issuer':'T1_PENDING','contract':contract,'contract_sha256':r.sha(r.canonical(contract))}
        raw=r.canonical(draft)
        with self.assertRaisesRegex(r.Stop,'approval_file_sha_mismatch'):r.validate_approval_document(raw,'f'*64)
        with self.assertRaisesRegex(r.Stop,'approval_not_issued'):r.validate_approval_document(raw,r.sha(raw))
        for field in ['contract_sha256','contract']:
            missing=dict(draft);missing.pop(field);b=r.canonical(missing)
            with self.assertRaises(r.Stop):r.validate_approval_document(b,r.sha(b))
        root,carry,lock,constants=self.setup_formal()
        with mock.patch.multiple(r,**constants),mock.patch.object(r,'HTTPTransport') as transport:
            with self.assertRaises(FileNotFoundError):r.run_authorized('0'*64)
            self.assertFalse(transport.called)
            constants['APPROVAL_PATH'].write_bytes(raw)
            with self.assertRaises(r.Stop):r.run_authorized(r.sha(raw))
            self.assertFalse(transport.called)

    def test_formal_partial_attempt_and_advanced_carry_never_retried(self):
        transport=FixtureTransport(fail_order=4)
        with self.assertRaisesRegex(r.Stop,'transport_error'):self.run_mock_formal(transport)
        self.assertEqual(len(transport.calls),4)
        def changed(root,carry,constants):carry.write_bytes(carry.read_bytes()+b'\n')
        again=FixtureTransport()
        with self.assertRaisesRegex(r.Stop,'no_resume'):self.run_mock_formal(again,changed)
        self.assertEqual(len(again.calls),0)

    def test_formal_bad_health_ID_header_and_role_stop_at_boundary(self):
        for order,change,expected_calls in [(1,lambda o:o.update(id=0),1),(1,lambda o:o.update(result='0x1'),3),(3,lambda o:o.update(result={}),3),(5,lambda o:o['result'].update(hash='0x'+'0'*64),5)]:
            tr=FixtureTransport(transform=lambda n,o:change(o) if n==order else None)
            with self.assertRaises(r.Stop):self.run_mock_formal(tr)
            self.assertEqual(len(tr.calls),expected_calls)
            if order==1:
                self.assertTrue(r.LAST_EXECUTION["transport_invoked"])
                self.assertEqual(r.read_carry(Path(r.LAST_EXECUTION["carry_path"]))["diagnostic_attempts"],27+expected_calls)
        bad=r.load_plan();bad[0]=dict(bad[0]);bad[0]['role']='BAD'
        with mock.patch.object(r,'load_plan',return_value=bad):
            with self.assertRaisesRegex(r.Stop,'plan_not_frozen'):self.run_mock_formal(FixtureTransport())
        with mock.patch.object(r,'TOTAL_LOGICAL_CAP',6309):
            with self.assertRaisesRegex(r.Stop,'logical_cap'):self.run_mock_formal(FixtureTransport())

    def test_fixed_T629_proof_and_T630_known_facts_no_global_writer_or_P4_probe(self):
        raw=(FIXTURE_ROOT/'inputs/proof.json').read_bytes();proof=r.validate_inactive_proof(raw)
        self.assertEqual(r.sha(raw),'78926496025887c4691c61f5e1a8c9126889d8b1cfab9b3f3511b39788cfd654')
        with self.assertRaisesRegex(r.Stop,'proof_sha'):r.validate_inactive_proof(raw+b' ')
        rows=proof['scope_evidence']+proof['pid_evidence'];calls=[]
        def run(argv,**kwargs):
            calls.append(argv);row=rows[len(calls)-1]
            return subprocess.CompletedProcess(argv,row['rc'],stdout=row['stdout'],stderr=row['stderr'])
        with mock.patch.object(r.subprocess,'run',side_effect=run):facts=r.known_facts()
        r.validate_facts(facts);self.assertEqual(len(calls),4)
        self.assertEqual(calls[2],['ps','-p','1985455','-o','pid='])
        self.assertTrue(all('P4' not in str(c) for c in calls))
        facts['pids'][0]['rc']=0
        with self.assertRaisesRegex(RuntimeError,'known_pid'):r.validate_facts(facts)
        import inspect
        self.assertEqual(list(inspect.signature(r.run_authorized).parameters),['expected_file_sha256'])
        source=(ROOT/'remaining5_reader.py').read_text()
        self.assertNotIn('--bypass',source);self.assertNotIn('--fixture',source);self.assertNotIn('--transport',source)


class TestActualLocalBoundary(unittest.TestCase):
    def test_T629_boundary_real_local_fs_proof_and_known_probe_validation(self):
        root,carry,lock=TestReader.fixture(self);proof_path=root/'proof.json';proof_path.write_bytes((FIXTURE_ROOT/'inputs/proof.json').read_bytes())
        proof=json.loads(proof_path.read_bytes());rows=proof['scope_evidence']+proof['pid_evidence'];calls=[]
        def fake_probe(argv,**kwargs):
            calls.append(argv);row=rows[(len(calls)-1)%4]
            return subprocess.CompletedProcess(argv,row['rc'],stdout=row['stdout'],stderr=row['stderr'])
        # Only legacy contents and OS probe returns are test injections. Real path/type,
        # no-symlink/stable-read, actual proof hash/parser, current-facts validator execute.
        with mock.patch.multiple(r,DATA2=root,SHARED_LOCK=lock,STAGING_ROOT=ROOT,INACTIVE_PROOF=proof_path,PROPOSED_REMOTE_OUTPUT=root/'new-output'),mock.patch.object(r,'legacy_check',return_value={'sha256':r.OLD_ACCOUNTING_SHA256,'counters':r.OLD_CARRY,'bytes':3695897}) as legacy,mock.patch.object(r.subprocess,'run',side_effect=fake_probe):
            r.check_current_boundary(fresh=True)
            self.assertEqual(len(calls),4);self.assertEqual(legacy.call_args.args,(r.LEGACY,))
            (root/'new-output').mkdir()
            with self.assertRaisesRegex(r.Stop,'output_exists'):r.check_current_boundary()
        link=root/'linked-proof.json';link.symlink_to(proof_path)
        with self.assertRaisesRegex(r.Stop,'symlink'):r.read_regular_bytes(link,65536)
        with self.assertRaisesRegex(r.Stop,'over_bound'):r.read_regular_bytes(proof_path,1)
        legacy_file=root/'local-legacy-negative';legacy_file.write_bytes(b'invalid\n')
        with self.assertRaisesRegex(RuntimeError,'legacy_sha'):r.legacy_check(legacy_file)

    def test_formal_approval_source_symlink_and_wrong_path_reject(self):
        root,carry,lock=TestReader.fixture(self);target=root/'not-approved.json';target.write_bytes(b'{}');link=root/'T640-approval.json';link.symlink_to(target)
        with mock.patch.object(r,'APPROVAL_PATH',link):
            with self.assertRaisesRegex(r.Stop,'symlink'):r.validate_approval('0'*64)
        with self.assertRaisesRegex(r.Stop,'approval_path'):r.validate_formal_paths(r.PROPOSED_REMOTE_OUTPUT,r.SHARED_CARRY,r.SHARED_LOCK,Path('/data2/liq-research-scope/approvals/T635-pending.json'))


if __name__ == "__main__": unittest.main(verbosity=2)
