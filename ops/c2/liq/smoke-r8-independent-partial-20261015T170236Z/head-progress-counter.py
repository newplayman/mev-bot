from pathlib import Path
import json,sys,copy
base=Path(__file__).parent;pkg=base/'package';sys.path[:0]=[str(pkg),str(pkg/'tests')]
import early_smoke as es,native_wei as nw,create_entrypoint as ce
from test_early_smoke import FakeRpc,Qual,FakeLock,write_gas_plan,CONTRACT,N,BF,HASH
class Progress(FakeRpc):
 def __init__(self):super().__init__();self.progress=False;self.latest_seen=0
 def call(self,method,params):
  value=super().call(method,params)
  if method=='eth_getBlockByNumber' and params[0]=='latest' and self.progress:
   self.latest_seen+=1
   if self.latest_seen==3:value={**value,'number':hex(N+1),'hash':'0x'+'bc'*32,'timestamp':hex(1792000001)}
  return value

d=base/'counter-fixture';d.mkdir();cd=es.encode_smoke_calldata(timestamp=1792000000,block_number=N)
gp=d/'gas.json';gp.write_text(json.dumps(write_gas_plan(d,cd)))
ap=d/'assets.json';ap.write_text(json.dumps({'schema':'rh-early-smoke-asset-probes/v1','complete':True,'tokens':[es.WETH],'allowances':[{'token':es.WETH,'spender':es.MORPHO}],'debts':[]}))
dep=d/'deployment.json';dep.write_text(json.dumps({'contract_address':CONTRACT,'chain_id':nw.CHAIN_ID,'deployer':nw.EOA,'runtime_sha256':nw.RUNTIME_SHA,'owner':nw.EOA,'pool_manager':ce.PM,'pending_owner':'0x'+'0'*40,'paused':False,'locked':1,'receipt_canonical_15':True}))
source=d/'source.json';source.write_text(json.dumps({'provenance_class':'sender_fresh_rpc','logical_rpc_count':0,'budget_scope':'sender_shared_46'}))
cs=d/'cross.json';cs.write_text(json.dumps({'schema':'rh-cross-sender-ledger-reconcile/v1','chain_id':nw.CHAIN_ID,'deployer':nw.EOA,'open_intents':0,'unknown_unresolved':0,'uncovered_nonces':0,'verdict':'RECONCILED','source_files':[{'path':source.name,'sha256':es.hash_file(source),'source_class':'sender_fresh_rpc','logical_rpc_count':0,'budget_scope':'sender_shared_46'}]}))
rpc=Progress();c=es.EarlySmokeCoordinator(root=pkg,rpc=rpc,gas_plan=gp,asset_plan=ap,deployment_path=dep,cross_sender_ledger=cs,qualification=Qual(),auth_path=None,ledger=nw.NativeWeiLedger(d/'isolated-ledger.jsonl'),bootstrap=nw.BootstrapProof.mock_for_tests(),lock_path=d/'isolated.lock',signer_factory=None,submit=None,stop=ce.StopUnion(paths=(d/'absent-stop',)),now=lambda:'2026-10-14T21:35:00Z',lock_factory=lambda:FakeLock(),mock_live=True)
c.deployment_address=c._load_deployment_address();prepared=c._prepare(locked=False);stationary=c._latest_pre_sign(copy.deepcopy(prepared),enforce=True)
rpc.progress=True;rpc.latest_seen=0
try:c._latest_pre_sign(copy.deepcopy(prepared),enforce=True);moving='UNEXPECTED_PASS'
except es.SmokeBlocked as exc:moving=str(exc)
res={'fixture_domain':'OFFLINE_SYNTHETIC_TRANSPORT_ONLY; actual source unchanged; not production evidence','prepare_data_pass':prepared['data_pass'],'stationary_head_decision':stationary[1],'ordinary_last_head_progress_N_to_N_plus_1':moving,'latest_calls_during_pre_sign':rpc.latest_seen,'signer_constructed':False,'signed_or_submitted':False,'real_network_calls':0}
(base/'head-progress-counter.json').write_text(json.dumps(res,indent=2)+'\n');print(json.dumps(res))
assert prepared['data_pass'] and stationary[1]['pass'] and moving=='PRE_SIGN_DYNAMIC_HEADER_CHANGED'
