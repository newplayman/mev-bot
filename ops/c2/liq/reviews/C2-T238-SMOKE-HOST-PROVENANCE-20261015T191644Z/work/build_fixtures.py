# builds input fixtures (ledger, deployment, cross-sender, asset-plan, gas-plan placeholder) outside cand
import sys,json
from pathlib import Path
sys.dont_write_bytecode=True
CAND=Path(sys.argv[1]);D=Path(sys.argv[2]);NONCE=int(sys.argv[3])
sys.path.insert(0,str(CAND))
import native_wei as nw,create_entrypoint as ce,early_smoke as es
D.mkdir(parents=True)
CONTRACT='0x1111111111111111111111111111111111111111';HASH='0x'+'ab'*32;N=100
(D/'deployment.json').write_text(json.dumps({'contract_address':CONTRACT,'chain_id':nw.CHAIN_ID,'deployer':nw.EOA,'runtime_sha256':nw.RUNTIME_SHA,'owner':nw.EOA,'pool_manager':ce.PM,'pending_owner':'0x'+'0'*40,'paused':False,'locked':1,'receipt_canonical_15':True}))
(D/'assets.json').write_text(json.dumps({'schema':'rh-early-smoke-asset-probes/v1','complete':True,'tokens':[es.WETH],'allowances':[{'token':es.WETH,'spender':es.MORPHO}],'debts':[]}))
(D/'cross-source.json').write_text(json.dumps({'fixture':'review-only','provenance_class':'sender_fresh_rpc','logical_rpc_count':0}))
(D/'cross.json').write_text(json.dumps({'schema':'rh-cross-sender-ledger-reconcile/v1','chain_id':nw.CHAIN_ID,'deployer':nw.EOA,'block_number':N,'block_hash':HASH,'nonce_latest':NONCE,'nonce_pending':NONCE,'open_intents':0,'unknown_unresolved':0,'uncovered_nonces':0,'verdict':'RECONCILED','source_files':[{'path':'cross-source.json','sha256':es.hash_file(D/'cross-source.json'),'source_class':'sender_fresh_rpc','logical_rpc_count':0}]}))
(D/'gas.json').write_text('{}')
(D/'qual-dummy.json').write_text('{}')
lock=D/'wallet.lock';lock.write_text('')
# ledger with next_nonce=318 (genesis via test-only proof; fixture construction only, not the CLI path)
with nw.WalletLock(lock,test_only=True) as held:
    nw.NativeWeiLedger(D/'ledger.jsonl').initialize(nw.BootstrapProof.mock_for_tests(),now_utc='2026-10-14T21:35:00Z',latest=318,pending=318,lock_token=held)
print('ok')
