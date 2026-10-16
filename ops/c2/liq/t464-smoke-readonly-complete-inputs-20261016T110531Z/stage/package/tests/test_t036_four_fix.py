import base64
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError

import create_entrypoint as ce
import early_smoke as es

OUT = Path(__file__).resolve().parents[1] / 'test-artifacts' / 't036'
(OUT / 'tmp').mkdir(parents=True, exist_ok=True)

class Clock:
    def __init__(self): self.t = 0.0; self.sleeps = []
    def now(self): return self.t
    def sleep(self, n): self.sleeps.append(n); self.t += n

class Rpc:
    def __init__(self, heads=None, reorg=False, status='0x1', forever_null=False):
        self.calls=[]; self.heads=list(heads or [115]); self.reorg=reorg; self.status=status; self.forever_null=forever_null
    def call(self, method, params):
        self.calls.append((method,params))
        if method=='eth_getTransactionReceipt':
            if self.forever_null: return None
            if len([x for x in self.calls if x[0]==method])==1: return None
            return {'blockNumber':'0x64','blockHash':'0x'+'a'*64,'transactionHash':'0x'+'b'*64,'status':self.status}
        if method=='eth_getTransactionByHash': return {'hash':'0x'+'b'*64,'blockHash':'0x'+'a'*64}
        if method=='eth_getBlockByNumber': return {'number':'0x64','hash':('0x'+'c'*64) if self.reorg else ('0x'+'a'*64)}
        if method=='eth_blockNumber': return hex(self.heads.pop(0) if len(self.heads)>1 else self.heads[0])
        raise AssertionError(method)

class T036Tests(unittest.TestCase):
    def stage(self):
        p=Path(tempfile.mkdtemp(prefix='t036-',dir=str(OUT/'tmp')))
        return p
    def test_signed_request_audit_success_and_rejection_redacts_raw_sentinel(self):
        d=self.stage(); raw=b'raw-signed-sentinel-7f3194'; hexraw=raw.hex(); b64=base64.b64encode(raw).decode()
        txhash='0x'+'1'*64
        def accept(url,body,headers):
            self.assertEqual(url,ce.OFFICIAL_URL);self.assertIn(hexraw.encode(),body);return 200,json.dumps({'jsonrpc':'2.0','id':1,'result':txhash}).encode()
        self.assertEqual(ce.AuditedOfficialSubmit(d/'success.jsonl',post=accept).submit_once(raw),txhash)
        def reject(url,body,headers):return 200,json.dumps({'jsonrpc':'2.0','id':1,'error':{'code':-32000,'message':'rejected'}}).encode()
        with self.assertRaises(ce.RunBlocked):ce.AuditedOfficialSubmit(d/'reject.jsonl',post=reject).submit_once(raw)
        def timeout(url,body,headers):raise TimeoutError(hexraw+' '+b64)
        with self.assertRaises(ce.RunBlocked):ce.AuditedOfficialSubmit(d/'timeout.jsonl',post=timeout).submit_once(raw)
        def http_error(url,body,headers):raise HTTPError(url,429,'rate',{},io.BytesIO((hexraw+' '+b64).encode()))
        with self.assertRaises(ce.RunBlocked):ce.AuditedOfficialSubmit(d/'http.jsonl',post=http_error).submit_once(raw)
        for p in d.iterdir():
            if p.is_file():
                blob=p.read_bytes();self.assertNotIn(hexraw.encode(),blob);self.assertNotIn(b64.encode(),blob)
        self.assertEqual(len(list(d.iterdir())),4)
    def test_receipt_null_then_head_plus15_and_minimum_wait(self):
        rpc=Rpc(heads=[114,115]);clock=Clock()
        got=ce.wait_canonical(rpc,'0x'+'b'*64,sleeper=clock.sleep,monotonic=clock.now)
        self.assertEqual(got['head'],115);self.assertGreaterEqual(got['head'],int(got['receipt']['blockNumber'],16)+15)
        self.assertEqual(clock.sleeps,[0.3,0.3]);self.assertTrue(all(x>=0.3 for x in clock.sleeps))
    def test_receipt_forever_null_bounded_and_fail_closed(self):
        rpc=Rpc(forever_null=True);clock=Clock()
        with self.assertRaisesRegex(ce.RunBlocked,'RECEIPT_NULL_15S_UNKNOWN'):ce.wait_canonical(rpc,'0x'+'b'*64,sleeper=clock.sleep,monotonic=clock.now)
        self.assertEqual(len(rpc.calls),50);self.assertAlmostEqual(clock.t,15.0);self.assertTrue(all(x>=0.3 for x in clock.sleeps))
    def test_receipt_reorg_and_status_fail_closed(self):
        for rpc,reason in ((Rpc(heads=[115],reorg=True),'RECEIPT_REORG_HASH_MISMATCH'),(Rpc(heads=[115],status='0x0'),'RECEIPT_STATUS_NOT_SUCCESS')):
            clock=Clock()
            with self.assertRaisesRegex(ce.RunBlocked,reason):ce.wait_canonical(rpc,'0x'+'b'*64,sleeper=clock.sleep,monotonic=clock.now)
    def test_receipt_future_head_fails_closed(self):
        clock=Clock()
        with self.assertRaisesRegex(ce.RunBlocked,'RECEIPT_FUTURE_BLOCK_UNKNOWN'):
            ce.wait_canonical(Rpc(heads=[99]),'0x'+'b'*64,sleeper=clock.sleep,monotonic=clock.now)
    def test_node_interface_abi_matches_bound_official_selector_and_layout(self):
        data=es.encode_node_interface('0x'+'1'*40,'0x1234')
        self.assertEqual(data[:10],'0x77d488a2')
        self.assertEqual(len(bytes.fromhex(data[10:])),160)

if __name__=='__main__': unittest.main(verbosity=2)
