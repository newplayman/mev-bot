"""Offline-only tests for trace context, sentinel validation and new client bounds."""
import contextlib, io, json, os, re, threading, time, unittest
import inspect
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock
from tools import run_probe_trace_slots as trace
from tools.node_readonly_rpc_client import NodeReadOnlyRpcClient, DisallowedRpcMethodError, PauseMarkerError, BudgetExceeded
from tools import rh_tax_probe_cache as cache

TOKEN='0x'+'11'*20; OTHER='0x'+'22'*20; KEY='0x'+'ab'*32
class Server:
    def __init__(self, responder):
        owner=self
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                req=json.loads(self.rfile.read(int(self.headers['Content-Length']))); owner.count+=1
                status,body=responder(req); data=json.dumps(body).encode(); self.send_response(status); self.send_header('Content-Length',str(len(data))); self.end_headers(); self.wfile.write(data)
            def log_message(self,*a): pass
        self.count=0; self.server=HTTPServer(('127.0.0.1',0),Handler); self.thread=threading.Thread(target=self.server.serve_forever,daemon=True); self.thread.start(); self.url=f'http://127.0.0.1:{self.server.server_port}'
    def close(self): self.server.shutdown(); self.server.server_close(); self.thread.join()

def call_stack(target): return ['0x0']*5+[target[2:].zfill(64),'0x0']
def compact_call_stack(target):
    stack=call_stack(target); stack[-2]=target[2:]; return stack
class TraceTests(unittest.TestCase):
    def test_next_round_pins_accepted_cache_and_new_stage_only(self):
        self.assertEqual(trace.EXPECTED_SOURCE_CACHE_SHA256,'ace2664dd07fea074e8bb39157c294de62f79a05f15b059b061a6ad81c482e39')
        self.assertEqual(trace.EXPECTED_SOURCE_CACHE_KEY_COUNT,1471)
        self.assertEqual(inspect.signature(trace.prepare_cache).parameters['expected_old'].default,1471)
        self.assertEqual(trace.EXPECTED_FAILED_KEYS_SHA256,'99534b3c20f70037a9acc383f7ab5f8620e673a0f584f756db5b849fbad70681')
        self.assertEqual(trace.EXPECTED_BYTECODE_SHA256,'e04e2e37c46d91ce73d53e223d26fba9a351e6774c9b8431aa1a2e1b7c8847b0')
        trace.validate_output_path(Path('/data/taxcache_staging/20261008c/trace-slots'),False)
        with self.assertRaisesRegex(SystemExit,'fixed 20261008c'):
            trace.validate_output_path(Path('/data/taxcache_staging/20261008b/trace-slots'),False)

    def test_short_and_padded_stack_words_normalize_to_same_candidate(self):
        compact_logs=[
            {'depth':1,'op':'DELEGATECALL','stack':compact_call_stack(OTHER)},
            {'depth':2,'op':'SLOAD','stack':['0xabc']},
            {'depth':1,'op':'STOP','stack':[]},
        ]
        padded_logs=[
            {'depth':1,'op':'DELEGATECALL','stack':call_stack(OTHER)},
            {'depth':2,'op':'SLOAD','stack':['0x'+'0'*61+'abc']},
            {'depth':1,'op':'STOP','stack':[]},
        ]
        compact=trace.extract_sloads({'structLogs':compact_logs},TOKEN)
        padded=trace.extract_sloads({'structLogs':padded_logs},TOKEN)
        expected='0x'+'0'*61+'abc'
        self.assertEqual(compact['status'],'OK'); self.assertEqual(padded['status'],'OK')
        self.assertEqual(compact['candidates'],[expected]); self.assertEqual(padded['candidates'],[expected])
        self.assertEqual(compact['candidate_records'][0]['storage_address'],TOKEN)
        self.assertEqual(compact['candidate_records'][0]['key'],padded['candidate_records'][0]['key'])

    def test_zero_odd_length_and_mixed_call_contexts(self):
        zero=trace.extract_sloads({'structLogs':[{'depth':1,'op':'SLOAD','stack':['0x0']},{'depth':1,'op':'STOP','stack':[]}]},TOKEN)
        odd=trace.extract_sloads({'structLogs':[{'depth':1,'op':'SLOAD','stack':['f']},{'depth':1,'op':'STOP','stack':[]}]},TOKEN)
        self.assertEqual(zero['candidates'],['0x'+'0'*64])
        self.assertEqual(odd['candidates'],['0x'+'0'*63+'f'])
        for op in ('CALL','STATICCALL','DELEGATECALL','CALLCODE'):
            parsed=trace.extract_sloads({'structLogs':[
                {'depth':1,'op':'SLOAD','stack':['0x1']},
                {'depth':1,'op':op,'stack':compact_call_stack(OTHER)},
                {'depth':2,'op':'SLOAD','stack':['2']},
                {'depth':1,'op':'STOP','stack':[]},
            ]},TOKEN)
            self.assertEqual(parsed['status'],'OK',op)
            if op in ('DELEGATECALL','CALLCODE'):
                self.assertEqual(parsed['candidate_records'][1]['code_address'],OTHER)
                self.assertEqual(parsed['candidate_records'][1]['storage_address'],TOKEN)
                self.assertEqual(parsed['candidates'],['0x'+'0'*63+'1','0x'+'0'*63+'2'])
            else:
                self.assertEqual(parsed['candidates'],['0x'+'0'*63+'1'])
                self.assertEqual(parsed['candidate_records'][0]['code_address'],TOKEN)
                self.assertEqual(parsed['external'][0]['code_address'],OTHER)
                self.assertEqual(parsed['external'][0]['storage_address'],OTHER)

    def test_all_invalid_stackword_shapes_fail_closed_with_bounded_diagnostic(self):
        invalid=['','0x'+'a'*65,'0x12xz',' 1','-1',1,-1]
        for value in invalid:
            parsed=trace.extract_sloads({'structLogs':[{'depth':1,'op':'SLOAD','stack':[value]}]},TOKEN)
            self.assertEqual(parsed['status'],'UNKNOWN',repr(value))
            self.assertEqual(parsed['reason'],'MALFORMED_TRACE:sload-key-malformed',repr(value))
            self.assertIn('invalid_stackword',parsed)
            self.assertEqual(parsed['invalid_stackword']['value_type'],type(value).__name__)
            self.assertLessEqual(len(parsed['invalid_stackword']['value_preview']),80)
        bad_call=call_stack(OTHER); bad_call[-2]='0x'+'g'*64
        parsed=trace.extract_sloads({'structLogs':[{'depth':1,'op':'CALL','stack':bad_call}]},TOKEN)
        self.assertEqual(parsed['status'],'UNKNOWN')
        self.assertEqual(parsed['reason'],'MALFORMED_TRACE:call-target-malformed')
        self.assertEqual(parsed['invalid_stackword']['op'],'CALL')

    def test_compact_word_does_not_pass_legacy_strict_width_mutation(self):
        compact={'structLogs':[
            {'depth':1,'op':'DELEGATECALL','stack':compact_call_stack(OTHER)},
            {'depth':2,'op':'SLOAD','stack':['0xabc']},
            {'depth':1,'op':'STOP','stack':[]},
        ]}
        current=trace.extract_sloads(compact,TOKEN)
        self.assertEqual(current['status'],'OK')
        def old_fixed_width(value):
            if not isinstance(value,str): raise ValueError('legacy-type')
            raw=value.removeprefix('0x')
            if not re.fullmatch(r'[0-9a-fA-F]{64}',raw): raise ValueError('legacy-fixed-width')
            return raw.lower()
        with mock.patch.object(trace,'normalize_stack_word',side_effect=old_fixed_width):
            mutated=trace.extract_sloads(compact,TOKEN)
        self.assertEqual(mutated['status'],'UNKNOWN')
        self.assertEqual(mutated['reason'],'MALFORMED_TRACE:call-target-malformed')

    def test_invalid_word_after_sload_stays_unknown_and_records_fixed_block_hash(self):
        block_hash='0x'+'34'*32
        malformed={'structLogs':[
            {'depth':1,'op':'SLOAD','stack':['0x1']},
            {'depth':1,'op':'CALL','stack':call_stack('0x'+'f'*65)},
        ]}
        class FakeClient:
            attempts_count=0; transport_failures=0
            def __init__(self): self.methods=[]
            def call_raw(self,method,params):
                self.methods.append(method); self.attempts_count+=1
                return {'ok':True,'result':malformed}
        fake=FakeClient(); data={'slots':{},'tax_results':{}}
        key=f'{TOKEN}|V2_PAIR|{OTHER}'
        rows={key:{'outcome':{'status':'SLOT_PROBE_FAILED'},'tok_base':TOKEN,'recipient_kind':'V2_PAIR','recipient':OTHER,'key':key}}
        with mock.patch.object(trace,'check_health',return_value={}):
            summary=trace.run_round(fake,data,rows,'0x00',{'blockHash':block_hash,'requireCanonical':True},lambda:{},Path(os.environ['TMPDIR']))
        evidence=summary['evidence'][0]
        self.assertEqual(fake.methods,['debug_traceCall'])
        self.assertEqual(evidence['trace_status'],'UNKNOWN')
        self.assertEqual(evidence['trace_block_hash'],block_hash)
        self.assertEqual(evidence['reason'],'MALFORMED_TRACE:call-target-malformed')
        self.assertEqual(evidence['invalid_stackword']['value_preview'],'f'*65)
        self.assertEqual(evidence['candidate_evidence'][0]['key'],'0x'+'0'*63+'1')
        self.assertEqual(data,{'slots':{},'tax_results':{}})

    def test_delegatecall_sload_maps_to_root_storage_and_call_excluded(self):
        logs=[{'depth':1,'op':'DELEGATECALL','stack':call_stack(OTHER)}, {'depth':2,'op':'SLOAD','stack':[KEY[2:]]}, {'depth':1,'op':'CALL','stack':call_stack(OTHER)}, {'depth':2,'op':'SLOAD','stack':['cd'*32]}, {'depth':1,'op':'STOP','stack':[]}]
        parsed=trace.extract_sloads({'structLogs':logs},TOKEN)
        self.assertEqual(parsed['status'],'OK'); self.assertEqual(parsed['candidates'],[KEY]); self.assertEqual(parsed['candidate_records'][0]['code_address'],OTHER); self.assertEqual(parsed['candidate_records'][0]['storage_address'],TOKEN); self.assertEqual(parsed['external'][0]['storage_address'],OTHER)
    def test_malformed_depth_or_stack_is_unknown(self):
        self.assertEqual(trace.extract_sloads({'structLogs':[{'depth':1,'op':'SLOAD','stack':[]}]},TOKEN)['status'],'UNKNOWN')
        self.assertEqual(trace.extract_sloads({'structLogs':[{'depth':1,'op':'CALL','stack':call_stack(OTHER)},{'depth':3,'op':'SLOAD','stack':[KEY[2:]]}]},TOKEN)['status'],'UNKNOWN')
        stale=[{'depth':1,'op':'CALL','stack':call_stack(OTHER)},{'depth':1,'op':'POP','stack':['0x0']},{'depth':1,'op':'CREATE','stack':['0x0']},{'depth':2,'op':'SLOAD','stack':[KEY[2:]]}]
        self.assertEqual(trace.extract_sloads({'structLogs':stale},TOKEN)['status'],'UNKNOWN')
        self.assertEqual(trace.extract_sloads({'structLogs':[{'depth':1,'op':'SLOAD','stack':[KEY[2:]]},{'depth':1,'op':'CALL','stack':call_stack(OTHER)},{'depth':2,'op':'SLOAD','stack':[KEY[2:]]}]},TOKEN)['reason'],'TRUNCATED_NESTED_FRAME')
    def test_malformed_trace_after_sload_never_uses_partial_candidate(self):
        malformed={'structLogs':[{'depth':1,'op':'SLOAD','stack':[KEY[2:]]},{'depth':3,'op':'SLOAD','stack':[('cd'*32)]}]}
        self.assertEqual(trace.extract_sloads(malformed,TOKEN)['status'],'UNKNOWN')
        class FakeClient:
            attempts_count=0; transport_failures=0
            def __init__(self): self.methods=[]
            def call_raw(self,method,params): self.methods.append(method); self.attempts_count+=1; return {'ok':True,'result':malformed}
        fake=FakeClient(); cache_data={'slots':{},'tax_results':{}}
        rows={f'{TOKEN}|V2_PAIR|{OTHER}':{'outcome':{'status':'SLOT_PROBE_FAILED'},'tok_base':TOKEN,'recipient_kind':'V2_PAIR','recipient':OTHER,'key':f'{TOKEN}|V2_PAIR|{OTHER}'}}
        with mock.patch.object(trace,'check_health',return_value={}):
            summary=trace.run_round(fake,cache_data,rows,'0x00',{},lambda:{},Path(os.environ['TMPDIR']))
        self.assertEqual(fake.methods,['debug_traceCall']); self.assertEqual(summary['evidence'][0]['trace_status'],'UNKNOWN')
    def test_candidate_requires_two_exact_sentinels(self):
        seen=[]
        class C:
            def call_raw(self,m,p):
                seen.append(p[2][TOKEN]['stateDiff'][KEY]); n=int(seen[-1],16)
                return {'ok':True,'result':trace._word(n)}
        self.assertTrue(trace.validate_candidate(C(),TOKEN,KEY,{'blockHash':'0x'+'01'*32,'requireCanonical':True})['ok']); self.assertEqual(len(seen),2)
        class Constant:
            def call_raw(self,m,p): return {'ok':True,'result':trace._word(7)}
        self.assertFalse(trace.validate_candidate(Constant(),TOKEN,KEY,{})['ok'])
    def test_cache_preserves_prior_success_and_raw_key_never_becomes_slot(self):
        old={'schema_version':'x','slots':{TOKEN:{'slot':8,'probed_at_utc':'old'}},'tax_results':{f'{TOKEN}|V2_PAIR|{OTHER}':{'status':'OK','probed_at_utc':'old','sent':'1'}}}
        clone=__import__('copy').deepcopy(old); cache.put_tax_result(clone,TOKEN,'V3_POOL',OTHER,1,{'status':'TAX_PROBE_FAILED','sent':0}); self.assertEqual(clone,old)
        cache.put_tax_result(clone,TOKEN,'V3_POOL',OTHER,1,{'status':'OK','sent':2,'received':1,'deficit_bps':5000.0}); self.assertEqual(clone['slots'],old['slots']); self.assertEqual(clone['tax_results'][f'{TOKEN}|V2_PAIR|{OTHER}'],old['tax_results'][f'{TOKEN}|V2_PAIR|{OTHER}'])
    def test_existing_ok_key_in_failure_list_is_not_traced_or_overwritten(self):
        key=f'{TOKEN}|V2_PAIR|{OTHER}'; old={'status':'OK','sent':'3','received':'3','deficit_bps':0,'rule_version':1,'probed_at_utc':'old'}
        class FakeClient:
            attempts_count=0; transport_failures=0
            def call_raw(self,*args): raise AssertionError('existing success must not reach RPC')
        data={'slots':{},'tax_results':{key:old}}
        rows={key:{'outcome':{'status':'SLOT_PROBE_FAILED'},'tok_base':TOKEN,'recipient_kind':'V2_PAIR','recipient':OTHER,'key':key}}
        result=trace.run_round(FakeClient(),data,rows,'0x00',{},lambda:{},Path(os.environ['TMPDIR']))
        self.assertEqual(result['skipped_existing_ok_keys'],1); self.assertEqual(data['tax_results'][key],old); self.assertEqual(result['attempts'],0)
    def test_original_tax_result_error_and_zero_are_not_cached(self):
        with mock.patch.object(trace.exec_sim,'test_transfer_tax',return_value={'error':'revert'}):
            out=trace.tax_result(None,'0x00',TOKEN,OTHER,'V2_PAIR',KEY); self.assertEqual(out['status'],'TAX_PROBE_FAILED')
        with mock.patch.object(trace.exec_sim,'test_transfer_tax',return_value={'sent':'0','received':'0'}):
            out=trace.tax_result(None,'0x00',TOKEN,OTHER,'V2_PAIR',KEY); self.assertEqual(out['status'],'TAX_PROBE_FAILED')
    def test_client_trace_allowlist_rate_none_and_guards(self):
        s=Server(lambda req:(200,{'jsonrpc':'2.0','id':req['id'],'result':{'structLogs':[]}}))
        try:
            c=NodeReadOnlyRpcClient(s.url,rate_limit=None,pause_marker_path='',cap=1)
            params=[{'to':TOKEN,'data':'0x'}, {'blockHash':'0x'+'01'*32,'requireCanonical':True},trace.TRACE_OPTIONS]
            self.assertTrue(c.call_raw('debug_traceCall',params)['ok']); self.assertEqual(c.min_interval,0)
            with self.assertRaises(BudgetExceeded): c.call_raw('debug_traceCall',params)
            with self.assertRaises(DisallowedRpcMethodError): c.call_raw('eth_sendRawTransaction',[])
            with self.assertRaises(DisallowedRpcMethodError): c.call_raw('debug_traceCall',[{'to':TOKEN},'latest',{}])
            self.assertEqual(s.count,1)
        finally:s.close()
    def test_marker_blocks_http_and_loopback_url_validation(self):
        s=Server(lambda req:(200,{'jsonrpc':'2.0','id':req['id'],'result':'0x1'}))
        try:
            parent=Path(os.environ['TMPDIR'])/'t006-marker-parent-file'
            if not parent.exists(): parent.write_text('marker-parent-is-a-file')
            c=NodeReadOnlyRpcClient(s.url,rate_limit=None,pause_marker_path=parent/'P4_WINDOW',cap=2)
            with self.assertRaises(PauseMarkerError): c.call_raw('eth_chainId',[])
            self.assertEqual(s.count,0)
        finally:s.close()
        with self.assertRaises(ValueError): NodeReadOnlyRpcClient('http://example.com:8547',pause_marker_path='')
    def test_failed_local_health_hook_sends_zero_http(self):
        s=Server(lambda req:(200,{'jsonrpc':'2.0','id':req['id'],'result':'0x1'}))
        try:
            c=NodeReadOnlyRpcClient(s.url,rate_limit=None,pause_marker_path='',pre_send_check=lambda _method: (_ for _ in ()).throw(RuntimeError('HEALTH_FAIL')))
            with self.assertRaisesRegex(RuntimeError,'HEALTH_FAIL'): c.call_raw('eth_chainId',[])
            self.assertEqual((s.count,c.attempts_count),(0,0))
        finally:s.close()
    def test_missing_or_nonfinite_health_measurements_fail_closed(self):
        with mock.patch.object(trace.shutil,'disk_usage',return_value=type('Usage',(),{'free':6*1024**3})()):
            with self.assertRaisesRegex(RuntimeError,'HEALTH_LOAD_UNAVAILABLE'):
                trace.check_health(None,Path(os.environ['TMPDIR']),lambda:{'load_per_cpu':float('nan'),'mem_available_bytes':3*1024**3})
            with self.assertRaisesRegex(RuntimeError,'HEALTH_MEMORY_UNAVAILABLE'):
                trace.check_health(None,Path(os.environ['TMPDIR']),lambda:{'load_per_cpu':0.2})
    def test_loopback_startup_and_due_head_refresh_do_not_deadlock(self):
        def respond(req):
            if req['method']=='eth_chainId': result='0x1237'
            elif req['method']=='eth_getBlockByNumber': result={'hash':'0x'+'01'*32,'timestamp':hex(int(time.time()))}
            else: result='0x'+'00'*32
            return 200,{'jsonrpc':'2.0','id':req['id'],'result':result}
        s=Server(respond)
        try:
            c=NodeReadOnlyRpcClient(s.url,rate_limit=None,pause_marker_path='',cap=10)
            g=trace.RuntimeGuard(c,Path(os.environ['TMPDIR']),health_fn=lambda:{'load_per_cpu':0.1,'mem_available_bytes':3*1024**3})
            c._pre_send_check=g
            self.assertEqual(c.call_raw('eth_chainId',[])['result'],'0x1237')
            head=c.call_raw('eth_getBlockByNumber',['latest',False])['result']; g.seed_head(head)
            guarded=trace.GuardedClient(c,g); g.last_head_check-=31
            self.assertTrue(guarded.call_raw('eth_call',[{'to':TOKEN,'data':'0x'},'latest'])['ok'])
            self.assertEqual(s.count,4)
        finally:s.close()
    def test_dry_run_accepts_external_path_without_creating_it_or_rpc(self):
        target=Path(os.environ['TMPDIR'])/'t006-dryrun-external-path'
        if target.exists(): self.fail('test target already exists')
        out=io.StringIO()
        with contextlib.redirect_stdout(out):
            rc=trace.main(['--rpc-url','http://127.0.0.1:18347','--source-cache','unused','--failed-keys','unused','--bytecode-dir','unused','--output-dir',str(target),'--pause-marker',str(target/'P4_WINDOW'),'--dry-run'])
        self.assertEqual(rc,0); self.assertFalse(target.exists()); self.assertEqual(json.loads(out.getvalue())['attempts'],0)

if __name__=='__main__': unittest.main()
