import json, pathlib, tempfile, unittest
from unittest.mock import patch
from tools.r044f_family_batch_client import Client, ENDPOINT, Stop, execute, validate

WORD='00'*32
class Fake:
    def __init__(self,mode='ok'):self.mode=mode;self.calls=[]
    def __call__(self,url,body,timeout):
        req=json.loads(body);req=req if isinstance(req,list) else [req];self.calls.append(req)
        if self.mode=='timeout' and len(self.calls)==4:raise TimeoutError('fixture timeout')
        if self.mode=='429' and len(self.calls)==4:return 429,b'{"error":"fixture rate"}'
        out=[]
        for x in req:
            m=x['method']; params=x.get('params',[]); call_data=params[0].get('data') if m=='eth_call' else None
            syncing={'syncing_object':{'startingBlock':'0x1','currentBlock':'0x10','highestBlock':'0x20'}}.get(self.mode,False)
            result={'eth_chainId':'0x1237','eth_syncing':syncing,'eth_blockNumber':'0x100'}.get(m,'0x'+WORD* (3 if call_data=='0x0902f1ac' else 7))
            out.append({'jsonrpc':'2.0','id':x['id'],'result':result})
        mode=self.mode
        if mode=='rpc_error' and len(self.calls)==4:out[0]={'jsonrpc':'2.0','id':out[0]['id'],'error':{'code':-32000,'message':'fixture error','data':{'reason':'fixture'}}}
        if mode=='reverse':out.reverse()
        if mode=='missing' and len(self.calls)==4:out.pop()
        if mode=='duplicate' and len(self.calls)==4:out.append(dict(out[0]))
        if mode=='wrong' and len(self.calls)==4:out[0]['id']='alien'
        if mode=='no_result' and len(self.calls)==4:out[0].pop('result')
        if mode=='bad_version' and len(self.calls)==4:out[0]['jsonrpc']='1.0'
        if mode=='short' and len(self.calls)==4:out[0]['result']='0x'
        if mode=='wrong_chain':out[0]['result']='0x1'
        return 200,json.dumps(out).encode()

def config():
    return json.loads((pathlib.Path(__file__).resolve().parents[1]/'out/r044f/path3/run_config.json').read_text())

class ClientE2E(unittest.TestCase):
    def test_100_real_http_method_path_and_reordered_ids(self):
        with tempfile.TemporaryDirectory() as d:
            f=Fake('reverse')
            with patch.object(Client,'http',f):s=execute(config(),pathlib.Path(d)/'run')
            self.assertEqual((s['elements_reserved'],s['success_elements'],s['status']),(100,100,'PASS'))
            self.assertEqual(s['http_batches'],10);self.assertGreaterEqual(s['peak_concurrency'],1);self.assertLessEqual(s['peak_concurrency'],7)
            rows=[json.loads(x) for x in (pathlib.Path(d)/'run/ledger.jsonl').read_text().splitlines()]
            self.assertEqual(len(rows),100);self.assertEqual(len({r['id'] for r in rows}),100)
            self.assertEqual(rows[0]['result'],'0x1237');self.assertTrue((pathlib.Path(d)/'run/raw/batch-01.json').exists())
            self.assertIn(rows[3]['pool_meta']['selector'],('0x0902f1ac','0x3850c7bd'))
            self.assertEqual(sum(r.get('method')=='eth_call' for r in rows),91)
            with self.assertRaises(FileExistsError):execute(config(),pathlib.Path(d)/'run',Fake())
    def test_preflight_counts_three_and_wrong_chain_stops_at_one(self):
        with tempfile.TemporaryDirectory() as d:
            s=execute(config(),pathlib.Path(d)/'run',Fake('wrong_chain'))
            self.assertEqual(s['elements_reserved'],1);self.assertEqual(s['http_batches'],1);self.assertEqual(s['success_elements'],1)
    def test_syncing_object_allows_smoke_but_not_head_state_ready(self):
        with tempfile.TemporaryDirectory() as d:
            s=execute(config(),pathlib.Path(d)/'run',Fake('syncing_object'))
            self.assertEqual(s['status'],'PASS');self.assertFalse(s['head_state_ready'])
    def test_unknown_failure_stops_queued_batches(self):
        c=config();c['concurrency']=1
        with tempfile.TemporaryDirectory() as d:
            f=Fake('missing');s=execute(c,pathlib.Path(d)/'run',f)
            self.assertEqual(len(f.calls),4);self.assertEqual(s['http_batches'],4);self.assertEqual(s['status'],'UNKNOWN_STOP')
            self.assertEqual(s['ledger_elements'],17);self.assertEqual(len({json.loads(x)['id'] for x in (pathlib.Path(d)/'run/ledger.jsonl').read_text().splitlines()}),17)
    def test_unknown_protocol_and_transport_errors_have_one_final_row(self):
        for mode in ('missing','duplicate','wrong','429','timeout','rpc_error','no_result','bad_version','short'):
            with self.subTest(mode=mode),tempfile.TemporaryDirectory() as d:
                f=Fake(mode);s=execute(config(),pathlib.Path(d)/'run',f);rows=[json.loads(x) for x in (pathlib.Path(d)/'run/ledger.jsonl').read_text().splitlines()]
                self.assertEqual(s['status'],'UNKNOWN_STOP');self.assertEqual(len(rows),s['elements_reserved']);self.assertEqual(len({r['id'] for r in rows}),len(rows))
                if mode=='rpc_error':self.assertIn('fixture error',json.dumps(rows))
    def test_request_cap_and_method_validation_at_batch_boundary(self):
        with tempfile.TemporaryDirectory() as d:
            c=Client(config(),pathlib.Path(d)/'run',Fake());items=config()['requests'][:14]
            with self.assertRaises(Stop):c.batch(items*4,1)
            self.assertEqual(c.http_count,0)
            for n in range(7):c.batch(items,n+1)
            self.assertEqual(c.used,98)
            with self.assertRaisesRegex(Stop,'request cap'):c.batch(items[:3],8)
            self.assertEqual((c.used,c.http_count),(98,7))
            with self.assertRaises(ValueError):c.batch([{'method':'eth_sendRawTransaction','params':[]}],1)
            with self.assertRaises(ValueError):c.batch([{'method':'eth_call','params':[]}],1)
            self.assertEqual(c.http_count,7)
            c.close()
    def test_config_rejections(self):
        for key,val in [('batch_size',51),('concurrency',9),('endpoint','http://other')]:
            c=config();c[key]=val
            with self.assertRaises(ValueError):validate(c)
        c=config();c['requests'][0]['method']='eth_accounts'
        with self.assertRaises(ValueError):validate(c)
        c=config();c['requests'][91]['params'][0]['toBlock']='0xb'
        with self.assertRaises(ValueError):validate(c)
        c=config();c['requests'][0]['params'][0]['data']='0x0902f1ac';c['requests'][0]['pool_meta']['is_v3']=True
        with self.assertRaises(ValueError):validate(c)

if __name__=='__main__':unittest.main()
