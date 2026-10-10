import json,hashlib,re,fcntl,collections,math
from pathlib import Path
from decimal import Decimal
from datetime import datetime,timezone
from scripts.liq_wsnet.r011_send_prepare import JsonRpcTransport
p=Path.cwd();cfg=json.loads((p/'r028-live-config.json').read_text());assert (p/'live-exit.json').exists()
t=JsonRpcTransport(timeout=30)
def rpc(method,params):return t.call(cfg['canonical_rpc'],method,params)
def canonical_position(h):
 r=rpc('eth_getTransactionReceipt',[h])
 if not r:return None,None,None
 b=rpc('eth_getBlockByNumber',[r['blockNumber'],True]);i=int(r['transactionIndex'],16)
 assert b['hash'].lower()==r['blockHash'].lower() and b['transactions'][i]['hash'].lower()==h.lower()
 return {'block':int(r['blockNumber'],16),'idx':i},r,b['transactions'][i]
rows=[json.loads(line) for line in (p/'journal-r036-live.jsonl').read_text().splitlines() if line] if (p/'journal-r036-live.jsonl').exists() else []
result_source=p/'journal-r036-live.jsonl.results.json'
if result_source.exists(): (p/'results-r036.json').write_bytes(result_source.read_bytes())
results=json.loads((p/'results-r036.json').read_text()).get('results',[]) if (p/'results-r036.json').exists() else []
account={'nonce_latest':rpc('eth_getTransactionCount',[cfg['eoa'],'latest']),'nonce_pending':rpc('eth_getTransactionCount',[cfg['eoa'],'pending']),'balance_wei':str(int(rpc('eth_getBalance',[cfg['eoa'],'latest']),16))};(p/'account-after.json').write_text(json.dumps(account,indent=2)+'\n')
sent={r['result']:r['nonce'] for r in rows if r['status'] in {'SEND_START','ACK','PENDING'} and re.fullmatch(r'0x[0-9a-fA-F]{64}',str(r.get('result','')))}
triggers={r['nonce']:r for r in rows if r['status']=='TRIGGER'};total=0;canonical=[];receipts={};log_proofs={};head=int(rpc('eth_blockNumber',[]),16);topic='0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67'
for h,nonce in sent.items():
 pos,r,tx=canonical_position(h);receipts[h]=r
 if not r:continue
 assert tx['from'].lower()==cfg['eoa'].lower() and tx['to'].lower()==cfg['eoa'].lower() and int(tx['value'],16)==0 and tx['input']=='0x'
 fee=int(r['gasUsed'],16)*int(r['effectiveGasPrice'],16);total+=fee
 trig=triggers.get(nonce);tp,tr,tt=canonical_position(trig['result']) if trig else (None,None,None)
 sample={'nonce':nonce,'own_hash':h,'own_position':pos,'trigger_hash':trig['result'] if trig else None,'trigger_position':tp,'trigger_sender':tt.get('from') if tt else None,'trigger_type':'未知','trigger_type_basis':'live tx hash does not have a proven trigger_tx/bot_tx role; same-pool order alone does not establish bot causality','fee_wei':fee,'competitor':None}
 if tp:
  upper=min(head,tp['block']+256);logs=rpc('eth_getLogs',[{'address':cfg['target_pool'],'fromBlock':hex(tp['block']),'toBlock':hex(upper),'topics':[topic]}]);log_proofs[str(nonce)]={'from_block':tp['block'],'to_block':upper,'logs':logs}
  later=sorted([l for l in logs if l.get('removed') is False and (int(l['blockNumber'],16),int(l['transactionIndex'],16))>(tp['block'],tp['idx'])],key=lambda l:(int(l['blockNumber'],16),int(l['transactionIndex'],16),int(l['logIndex'],16)))
  if later:
   l=later[0];cp,cr,ct=canonical_position(l['transactionHash']);assert cp['block']==int(l['blockNumber'],16) and cp['idx']==int(l['transactionIndex'],16) and cr['blockHash']==l['blockHash']
   sample['competitor']={'hash':l['transactionHash'],'position':cp,'definition':'first canonical same-pool V3 Swap strictly after trigger within 256-block observation window; not causal bot proof'}
  sample['own_delta_block']=pos['block']-tp['block']
  if sample['competitor']:sample['competitor']['delta_block']=sample['competitor']['position']['block']-tp['block']
 canonical.append(sample)
before=json.loads((p/'account-before.json').read_text());ledger=json.loads((p/'budget-ledger.json').read_text());delta=int(before['balance_wei'])-int(account['balance_wei']);spend=Decimal(total)/Decimal(10**18)*Decimal(cfg['eth_usd_upper_bound']);spot=Decimal(total)/Decimal(10**18)*Decimal(cfg['eth_usd'])
unresolved=set()
for row in rows:
 k=(row.get('task_run_id',row.get('run_id')),row['nonce'])
 if row['status'] in {'SETTLED','NOT_SENT_DISCARDED'}:unresolved.discard(k)
 elif row['status'] in {'ARMED','SIGNED','INTENT','PENDING','SEND_START','UNKNOWN','CANONICAL_WINNER','RECEIPT'}:unresolved.add(k)
def q(values,percent):
 values=sorted(values)
 if not values:return None
 ix=(len(values)-1)*percent;lo=math.floor(ix);hi=math.ceil(ix);return values[lo]+(values[hi]-values[lo])*(ix-lo)
def dist(values):return {'n':len(values),'p50':q(values,.5),'p90':q(values,.9),'values':values}
metrics={}
for key in ['recv_to_decode_ns','decode_to_match_ns','queue_delay_ns','match_to_send_start_ns','recv_to_send_ns']:
 metrics[key]=dist([r['timing_ns'][key]/1e6 for r in results if type(r.get('timing_ns',{}).get(key)) is int])
metrics['queue_to_send_start_ns']=dist([(r['timing_ns']['match_to_send_start_ns']-r['timing_ns']['queue_delay_ns'])/1e6 for r in results if type(r.get('timing_ns',{}).get('queue_delay_ns')) is int])
for route in ['eira_az3','blockrazor_us']:metrics['send_to_ack_'+route]=dist([r['timing_ns']['send_start_to_ack_ns'][route]/1e6 for r in results if type(r.get('timing_ns',{}).get('send_start_to_ack_ns',{}).get(route)) is int])
lock=Path('/home/ubuntu/ohio_research/liq-feed.lock').open('a+')
try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB);available=True;fcntl.flock(lock,fcntl.LOCK_UN)
except BlockingIOError:available=False
lock.close()
unknown=sum(r['status']=='UNKNOWN' for r in rows);exitdoc=json.loads((p/'live-exit.json').read_text());safe=delta==total and account['nonce_latest']==account['nonce_pending'] and not unresolved and all(receipts.values()) and int(account['nonce_latest'],16)==int(before['nonce_latest'],16)+len(canonical)
out={'utc':datetime.now(timezone.utc).isoformat(),'live_exit':exitdoc,'before':before,'after':account,'canonical_samples':canonical,'sent_count':len(sent),'canonical_receipt_count':len(canonical),'settled_count':sum(r['status']=='SETTLED' for r in rows),'journal_unknown_count':unknown,'unresolved_nonce_keys':sorted(unresolved),'gas_fee_wei':total,'balance_delta_wei':delta,'balance_delta_matches_gas':delta==total,'gas_usd_spot':str(spot),'gas_usd_upper':str(spend),'today_gas_usd_upper':str(Decimal(ledger['today_settled_usd'])+spend),'cumulative_gas_usd_upper':str(Decimal(ledger['cumulative_settled_usd'])+spend),'accounting_closed':safe,'results_count':len(results),'stale_by_reason':dict(collections.Counter(r.get('stale_reason','UNSPECIFIED') for r in rows if r['status']=='TRIGGER_STALE')),'hotpath_fsync_values':[r.get('hotpath_fsync_count') for r in results],'hotpath_all_zero':bool(results) and all(r.get('hotpath_fsync_count')==0 for r in results),'own_delta_block_distribution':dist([s['own_delta_block'] for s in canonical if 'own_delta_block' in s]),'own_idx_distribution':dist([s['own_position']['idx'] for s in canonical]),'competitor_delta_block_distribution':dist([s['competitor']['delta_block'] for s in canonical if s['competitor']]),'competitor_idx_distribution':dist([s['competitor']['position']['idx'] for s in canonical if s['competitor']]),'timing_ms':metrics,'feed_flock_available_after':available,'trigger_types':dict(collections.Counter(s['trigger_type'] for s in canonical))}
(p/'reconciliation.json').write_text(json.dumps(out,indent=2)+'\n');(p/'canonical-receipts.json').write_text(json.dumps(receipts,indent=2)+'\n');(p/'competition-log-proofs.json').write_text(json.dumps(log_proofs)+'\n')
for c in t.connections.values():c.close()
print(json.dumps({'accounting_closed':safe,'canonical_count':len(canonical),'settled_count':out['settled_count'],'unknown':unknown,'unresolved':len(unresolved),'spot_usd':str(spot),'nonce_latest':account['nonce_latest'],'nonce_pending':account['nonce_pending']}),flush=True)
