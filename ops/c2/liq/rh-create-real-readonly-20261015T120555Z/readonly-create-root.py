import sys,os,json,time,pathlib,hashlib,fcntl,urllib.request,traceback
root=pathlib.Path(sys.argv[1]).resolve();pkg=root/'package';out=root/'results';out.mkdir(exist_ok=False)
sys.dont_write_bytecode=True
state={'rpc_attempts':0,'last_start_mono':0.0,'key_reads':0,'wallet_locks':0,'ledger_writes':0,'sign':False,'send':False}
def audit(event,args):
 if event=='open':
  path=args[0]
  if isinstance(path,(str,bytes,os.PathLike)):
   p=os.fsdecode(path)
   if '/.secrets/' in p or p.endswith('.pem'):raise RuntimeError('PRIVATE_CREDENTIAL_READ_BLOCKED')
   mode=args[1];flags=args[2] if len(args)>2 else 0;write=(isinstance(mode,str) and any(c in mode for c in 'wax+')) or (isinstance(flags,int) and bool(flags&(os.O_WRONLY|os.O_RDWR|os.O_CREAT|os.O_TRUNC|os.O_APPEND)))
   if write and not pathlib.Path(p).resolve().is_relative_to(out):raise RuntimeError('WRITE_OUTSIDE_READONLY_EVIDENCE_BLOCKED')
 if event=='socket.connect':
  address=args[1]
  if address!=('172.31.20.134',8547):raise RuntimeError('NETWORK_ROUTE_BLOCKED')
def no_flock(*a,**k):raise RuntimeError('READONLY_FLOCK_BLOCKED')
fcntl.flock=no_flock
sys.addaudithook(audit);sys.path.insert(0,str(pkg));import create_entrypoint as ce;import native_wei as nw
source_index=json.loads((root/'transfer-index.json').read_text());before={n:hashlib.sha256((root/n).read_bytes()).hexdigest() for n in source_index};assert before==source_index
proof=nw.BootstrapProof.load(root/'bootstrap-dir');assert proof.proof_sha256=='60ad5b4dc7c5e77b0db0683c345f3f21557004be2e81e4648c22b8d4c642cc5b' and proof.daily_rebuilt
proof.authorize_genesis(nw.utc_now(),318,318)
qual=ce.ProductionQualification(root/'ops/c2/liq/rh-create-qualification-20261015T112353Z/manifest.json',current_sender_sha=ce.hash_file(pkg/'create_entrypoint.py'),package=ce.binding_for_current_package(pkg),trusted_root_sha256='908a87c7f914ad22c2e7f229a1ecbdf872affd444ccdbeb8707354caba655130')
q=qual.check('create');ce.exclusive_write(out/'qualification-before.json',nw.canonical_json(q));assert q['state']=='ACCEPT',q
bundle=ce.FrozenBundle(pkg/'ArbExecutorV3.sol',pkg/'runtime.bin',pkg/'initcode.bin',pkg/'r2_sender.py',entrypoint=pkg/'create_entrypoint.py',native=pkg/'native_wei.py',config=pkg/'runtime-config.json')
def forbidden(*a,**k):raise RuntimeError('READONLY_SIGNER_SUBMIT_OR_LOCK_BLOCKED')
opener=urllib.request.build_opener(urllib.request.ProxyHandler({}));allowed={'eth_chainId','eth_syncing','eth_getBlockByNumber','eth_getTransactionCount','eth_getBalance','eth_getCode','eth_estimateGas'}
def post(url,body,headers):
 assert url=='http://172.31.20.134:8547';req=json.loads(body);assert req['method'] in allowed and state['rpc_attempts']<46
 time.sleep(max(0,.55-(time.monotonic()-state['last_start_mono'])));state['last_start_mono']=time.monotonic();state['rpc_attempts']+=1;seq=state['rpc_attempts'];started=time.time_ns()
 ce.exclusive_write(out/f'transport-{seq:02d}-request.raw',body)
 ce.append_jsonl(out/'transport-attempts.jsonl',{'seq':seq,'method':req['method'],'params':req['params'],'started_unix_ns':started,'request_sha256':hashlib.sha256(body).hexdigest()})
 request=urllib.request.Request(url,data=body,headers=headers,method='POST')
 with opener.open(request,timeout=8) as response:status=response.status;raw=response.read(2*1024**2+1)
 ce.exclusive_write(out/f'transport-{seq:02d}-response.raw',raw);assert status==200 and len(raw)<=2*1024**2
 parsed=json.loads(raw);assert parsed.get('id')==req['id'] and 'error' not in parsed
 if req['method']=='eth_getTransactionCount':assert nw.parse_hex(parsed['result'])==318,'BOOTSTRAP_NONCE_CHANGED_STOP'
 if req['method']=='eth_getBalance':assert nw.parse_hex(parsed['result'])==proof.baseline_balance_wei,'BOOTSTRAP_BALANCE_CHANGED_STOP'
 return status,raw
coordinator=ce.CreateCoordinator(bootstrap=proof,bundle=bundle,ledger=nw.NativeWeiLedger(pathlib.Path('/home/ubuntu/ohio_research/rh-native-wei-ledger.jsonl')),lock_path=pathlib.Path('/home/ubuntu/ohio_research/probe-wallet.lock'),stop_union=ce.StopUnion(),qualification=qual,authorization_path=None,signer_factory=forbidden,submit_transport=None,source_runtime_path=pkg/'runtime.bin',initcode_path=pkg/'initcode.bin',lock_factory=forbidden)
rpc=ce.EvidenceRpc(out,scope='preflight',limit=16,interval=0,post=post);result={};rc=2
try:
 result=coordinator.run(mode='readonly',out=out,rpc=rpc,stage='create')
 ready=result.get('data_gates_pass') is True and result.get('stage_qualification',{}).get('state')=='ACCEPT' and result.get('fresh_gate',{}).get('pass') is True and result.get('sign_boundary')=='BEFORE_SIGNER_FACTORY'
 current=result.get('current',{});ready=ready and current.get('nonce_latest')==318 and current.get('nonce_pending')==318 and current.get('balance_wei')==proof.baseline_balance_wei
 assert all(result.get(k) is False for k in ['key_read','sign','send','production_lock_touched','ledger_written','signer_factory_reached'])
 ce.exclusive_write(out/'readonly-result.json',(json.dumps(result,indent=2)+'\n').encode());rc=0 if ready else 2
except Exception as e:
 ce.exclusive_write(out/'exception.json',nw.canonical_json({'type':type(e).__name__,'message':str(e),'rpc_attempts':state['rpc_attempts']}));result={'exception':str(e)}
after={n:hashlib.sha256((root/n).read_bytes()).hexdigest() for n in source_index};unchanged=after==source_index;rc=rc if unchanged else 2
summary={'readonly_gate_pass':rc==0,'raw_source_status':result.get('status'),'data_gates_pass':result.get('data_gates_pass'),'qualification':result.get('stage_qualification',{}).get('state'),'fresh_gate':result.get('fresh_gate'),'current':result.get('current'),'unsigned_tx':result.get('unsigned_tx'),'rpc_attempts':state['rpc_attempts'],'sender_global_remaining_before':46,'sender_global_remaining_after':46-state['rpc_attempts'],'transfer_source_n':len(source_index),'source_sha_unchanged':unchanged,'proof_sha256':proof.proof_sha256,'proof_expires_utc':'2026-10-16T00:00:00Z','key_read':False,'wallet_lock':False,'ledger_write':False,'sign':False,'send':False,'error':result.get('exception')}
ce.exclusive_write(out/'root-summary.json',(json.dumps(summary,indent=2)+'\n').encode());print(json.dumps(summary),flush=True);raise SystemExit(rc)
