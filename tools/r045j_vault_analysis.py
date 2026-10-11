#!/usr/bin/env python3
"""Offline ERC-4626-shaped event observability audit over frozen receipt caches."""
import argparse, csv, hashlib, importlib.util, json, os, re
from collections import Counter, defaultdict
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
SRC=Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis')
INPUTS=[SRC/'fleet_revenue_20261004/rpc_cache.jsonl',SRC/'fleet_tactics_20261004/rpc_cache.jsonl']
L=importlib.util.spec_from_file_location('r045i',ROOT/'tools/r045i_settlement_analysis.py'); mod=importlib.util.module_from_spec(L); L.loader.exec_module(mod)
SIGS={'deposit':'Deposit(address,address,uint256,uint256)','withdraw':'Withdraw(address,address,address,uint256,uint256)','transfer':'Transfer(address,address,uint256)'}
TOP={k:mod.get_keccak256(v).lower() for k,v in SIGS.items()}
ADDR=re.compile(r'^0x[0-9a-fA-F]{40}$')

def sha(path):
 h=hashlib.sha256();
 with open(path,'rb') as f:
  for b in iter(lambda:f.read(1<<20),b''): h.update(b)
 return h.hexdigest()

def parse_log(log):
 topics=log.get('topics')
 if not isinstance(topics,list) or not topics: return None,'missing_topics'
 t=str(topics[0]).lower(); kind=next((k for k,v in TOP.items() if v==t),None)
 if kind is None:return None,None
 want={'deposit':3,'withdraw':4,'transfer':3}[kind]
 if len(topics)!=want:return None,'topic_count'
 addrs=[]
 for x in topics[1:]:
  a,e=mod.parse_indexed_address(x)
  if e:return None,'address_padding_or_topic'
  addrs.append(a)
 words,e=mod.parse_data_words(log.get('data',''),2 if kind in ('deposit','withdraw') else 1)
 if e:return None,'data_'+e
 if not ADDR.fullmatch(str(log.get('address',''))):return None,'emitter_address'
 try:
  ix=log.get('logIndex'); ix=int(ix,16) if isinstance(ix,str) else int(ix)
 except Exception:return None,'log_identity'
 return {'kind':kind,'emitter':log['address'].lower(),'indexed':addrs,'assets':words[0] if kind in ('deposit','withdraw') else None,'shares':words[1] if kind in ('deposit','withdraw') else None,'value':words[0] if kind=='transfer' else None,'logIndex':ix},None

def analyze(paths=INPUTS):
 receipts=mod.load_receipts_from_rpc_cache([str(p) for p in paths]); good=receipts['successful_receipts']; ctr=Counter(); events=[]; rejects=[]; blocks=set(); by_vault=defaultdict(list); txevents=defaultdict(list); actors=set()
 for group in ('successful_receipts','failed_receipts','missing_receipts'):
  for receipt in receipts[group].values():
   try:
    raw=receipt.get('blockNumber'); blocks.add(int(raw,16) if isinstance(raw,str) else int(raw))
   except Exception:pass
 for tx,r in good.items():
  receipt_tx=str(r.get('transactionHash','')).lower()
  if not re.fullmatch(r'0x[0-9a-f]{64}',receipt_tx) or receipt_tx!=tx:
   ctr['receipt_identity_conflict']+=1;continue
  try: bn=int(r.get('blockNumber','0x0'),16) if isinstance(r.get('blockNumber'),str) else int(r.get('blockNumber',0))
  except Exception: ctr['bad_block_identity']+=1; continue
  logs=r.get('logs',[])
  if not isinstance(logs,list):ctr['malformed_logs_array']+=1; continue
  identity_bad=False
  for log in logs:
   if not isinstance(log,dict):continue
   ltx=log.get('transactionHash'); lb=log.get('blockNumber')
   try: lb=int(lb,16) if isinstance(lb,str) else int(lb) if lb is not None else bn
   except Exception:identity_bad=True;break
   if (ltx is not None and str(ltx).lower()!=tx) or lb!=bn:identity_bad=True;break
  if identity_bad:ctr['receipt_identity_conflict']+=1;continue
  cleaned,conflict,reason=mod.sanitize_receipt_logs(logs)
  if conflict:ctr['internal_log_conflicts']+=1; continue
  for log in cleaned:
   topics=log.get('topics')
   if not isinstance(topics,list) or not topics or str(topics[0]).lower() not in set(TOP.values()):continue
   parsed,err=parse_log(log)
   if err:ctr['malformed_'+err]+=1; rejects.append({'tx':tx,'block':bn,'error':err});continue
   if not parsed:continue
   parsed.update(tx=tx,block=bn,logAddress=log.get('address','').lower()); events.append(parsed); txevents[tx].append(parsed); by_vault[parsed['emitter']].append(parsed)
   if parsed['kind'] in ('deposit','withdraw'):
    ctr[parsed['kind']]+=1
    if parsed['kind']=='deposit':parsed.update(sender=parsed['indexed'][0],owner=parsed['indexed'][1]);actors.add(parsed['owner'])
    else:parsed.update(sender=parsed['indexed'][0],receiver=parsed['indexed'][1],owner=parsed['indexed'][2]);actors.update((parsed['owner'],parsed['receiver']))
   else:ctr['transfer']+=1
 # use share transfer mint/burn to corroborate shape; never count it as additional cash flow
 candidates=[]; pair_count=0; rate_pairs=[]; pairs=[]
 for vault,evs in by_vault.items():
  ops=[e for e in evs if e['kind'] in ('deposit','withdraw')]
  for e in ops:
   if e['shares']==0 or e['assets']==0: e['status']='DEGENERATE'; e['rate']='N/A'; ctr['degenerate']+=1
   else:e['status']='SHAPE_CANDIDATE'; e['rate_raw_assets_per_share']=f"{e['assets']}/{e['shares']}"; rate_pairs.append((vault,e['assets'],e['shares'],e['block']))
   owner=e['owner']
   share=next((t for t in txevents[e['tx']] if t['kind']=='transfer' and t['emitter']==vault and ((e['kind']=='deposit' and t['indexed'][0]=='0x'+'0'*40 and t['indexed'][1]==owner and t['value']==e['shares']) or (e['kind']=='withdraw' and t['indexed'][1]=='0x'+'0'*40 and t['indexed'][0]==owner and t['value']==e['shares']))),None)
   e['share_transfer_correlated']=bool(share); e['interface_status']='SHAPE_WITH_SHARE_TRANSFER' if share else 'UNVERIFIED_INTERFACE'
   e['underlying']='UNKNOWN'; e['asset_cashflow_status']='UNKNOWN' if not share else 'SHARE_SIDE_ONLY_UNDERLYING_UNKNOWN'
   e['economic_sample']='UNKNOWN'; e['tx_actor_match']='UNKNOWN'; e['gas_same_asset']='UNKNOWN'; e['trace_native']='MISSING'
   candidates.append(e)
 # pair deposit/withdraw only within exact same tx/vault; identities and asset closure are unresolved absent token mapping
 for tx,evs in txevents.items():
  for d in [e for e in evs if e['kind']=='deposit']:
   for w in [e for e in evs if e['kind']=='withdraw' and e['emitter']==d['emitter']]:
    pair_count+=1; pairs.append({'tx':tx,'vault':d['emitter'],'deposit_assets':d['assets'],'withdraw_assets':w['assets'],'deposit_shares':d['shares'],'withdraw_shares':w['shares'],'actor_asset_closed':'UNKNOWN','arbitrage':'UNKNOWN','reason':'underlying mapping, actor/transaction correspondence, gas denomination and trace unavailable'})
 # consecutive sampled events only if receipt blocks adjacent; no interpolation across gaps
 ordered=sorted(rate_pairs,key=lambda x:(x[0],x[3])); continuity=0; gaps=[]; rate_changes=[]
 grouped=defaultdict(list)
 for row in ordered:grouped[row[0]].append(row)
 for vault,rows in grouped.items():
  for a,b in zip(rows,rows[1:]):
   delta=a[1]*b[2]-b[1]*a[2]
   status='SAME_BLOCK_ORDER_AMBIGUOUS' if a[3]==b[3] else ('ADJACENT_SAMPLED_BLOCKS' if b[3]==a[3]+1 else 'BLOCK_GAP_NO_INTERPOLATION')
   if status=='ADJACENT_SAMPLED_BLOCKS':continuity+=1
   if b[3]>a[3]+1:gaps.append({'vault':vault,'from':a[3],'to':b[3],'missing_blocks':b[3]-a[3]-1})
   rate_changes.append({'vault':vault,'from_block':a[3],'to_block':b[3],'from_assets':a[1],'from_shares':a[2],'to_assets':b[1],'to_shares':b[2],'delta_numerator':delta,'delta_denominator':a[2]*b[2],'status':status,'underlying_identity':'UNKNOWN'})
 # sampled blocks are not chain completeness; receipt block range and adjacency only
 sortedblocks=sorted(blocks); ranges=[]
 for n in sortedblocks:
  if not ranges or n>ranges[-1][1]+1:ranges.append([n,n])
  else:ranges[-1][1]=n
 malformed=sum(v for k,v in ctr.items() if k.startswith('malformed_'))
 verified_cash=sum(e['asset_cashflow_status']=='VERIFIED' for e in candidates)
 economic=sum(e['economic_sample']=='VERIFIED' for e in candidates)
 candidate_vaults=len({e['emitter'] for e in candidates})
 summary={'inputs':[{'path':str(p),'sha256':sha(p),'bytes':p.stat().st_size} for p in paths],'topics':TOP,'coverage':{'unique_receipts':receipts['audit']['total_dedup_txs']+receipts['audit']['conflict_count'],'successful':len(good),'failed':len(receipts['failed_receipts']),'missing_status':len(receipts['missing_receipts']),'conflicting_receipts':receipts['audit']['conflict_count'],'blocks':len(blocks),'block_range_count':len(ranges),'sampled_block_gaps':sum(max(0,b[0]-a[1]-1) for a,b in zip(ranges,ranges[1:])),'malformed_events':malformed,'block_receipt_blocks':receipts['audit']['complete_blocks_count']},'counts':dict(ctr),'candidate_vaults':candidate_vaults,'transfer_emitters':len(by_vault),'candidate_events':len(candidates),'unique_actors_indexed':len(actors),'rate_pair_observations':len(rate_pairs),'same_tx_deposit_withdraw_pairs':pair_count,'verified_cashflow_n':verified_cash,'economic_sample_n':economic,'adjacent_same_vault_rate_observations':continuity,'decision':decision(len(rate_pairs),verified_cash,economic,malformed,receipts['audit']['conflict_count'])}
 summary['same_vault_observed_rate_changes']=len(rate_changes)
 return summary,events,candidates,pairs,rejects,gaps,receipts,ranges,rate_changes

def decision(n,cash,econ,malformed,conflicts,verified_negative=0):
 return {'tier':'PROCEED' if econ>=3 else ('ABANDON' if verified_negative>=3 else 'STANDBY_UNKNOWN'),'eligible_economic_n':econ,'minimum_n':3,'eligible_cashflow_n':cash,'verified_negative_n':verified_negative,'candidate_n':n,'excluded_degenerate_from_total':True,'rationale_vars':{'malformed':malformed,'conflicts':conflicts}}

def main():
 ap=argparse.ArgumentParser(); ap.add_argument('--out',default=str(ROOT/'out/r045j/data')); ap.add_argument('--inputs',nargs='*'); a=ap.parse_args(); out=Path(a.out);out.mkdir(parents=True,exist_ok=True); paths=[Path(x) for x in a.inputs] if a.inputs else INPUTS
 s,ev,cand,pairs,rej,gaps,rec,ranges,changes=analyze(paths)
 candidate_keys={(e['tx'],e['emitter']) for e in cand}
 evidence=[e for e in ev if e['kind'] in ('deposit','withdraw') or (e['kind']=='transfer' and (e['tx'],e['emitter']) in candidate_keys)]
 for name,obj in [('summary.json',s),('events.json',evidence),('candidates.json',cand),('same_tx_pairs.json',pairs),('rate_changes.json',changes),('malformed.json',rej),('gaps.json',gaps),('block_ranges.json',ranges)]: (out/name).write_text(json.dumps(obj,indent=2,sort_keys=True)+'\n')
 with (out/'events.csv').open('w') as f:
  fields=['tx','block','kind','emitter','indexed','assets','shares','value','status','rate_raw_assets_per_share','share_transfer_correlated','interface_status','underlying','asset_cashflow_status','economic_sample']; w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore');w.writeheader();w.writerows(cand)
 manifest={'source_sha256':sha(ROOT/'tools/r045i_settlement_analysis.py'),'analyzer_sha256':sha(Path(__file__)),'artifact_sha256':{p.name:sha(p) for p in out.iterdir() if p.is_file() and p.name!='manifest.json'},'inputs':s['inputs']};(out/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
 decision_text={'PROCEED':'推进','STANDBY_UNKNOWN':'待命（UNKNOWN）','ABANDON':'放弃'}[s['decision']['tier']]
 lines=['[DONE] R045j ERC4626 形状观测','',f"判据档位：{decision_text}；候选事件 {s['candidate_events']}，经济样本 {s['economic_sample_n']}/{s['decision']['minimum_n']}，已核实净负样本 {s['decision']['verified_negative_n']}/{s['decision']['minimum_n']}。",f"结论为负是可接受、甚至预期的结果；不粉饰。数据档位来自 summary.json 的 decision.tier。",'',f"覆盖：unique receipts {s['coverage']['unique_receipts']}（成功 {s['coverage']['successful']}、失败 {s['coverage']['failed']}、missing status {s['coverage']['missing_status']}、跨源冲突 {s['coverage']['conflicting_receipts']}）；blocks {s['coverage']['blocks']}，block receipt batches {s['coverage']['block_receipt_blocks']}，range 数 {s['coverage']['block_range_count']}，采样缺口 {s['coverage']['sampled_block_gaps']}。采样连续 receipt blocks 不代表全链连续。",f"事件：Deposit {s['counts'].get('deposit',0)}、Withdraw {s['counts'].get('withdraw',0)}、malformed {s['coverage']['malformed_events']}；candidate vaults {s['candidate_vaults']}、actors {s['unique_actors_indexed']}、raw rate pairs {s['rate_pair_observations']}、相邻同 vault 观测 {s['adjacent_same_vault_rate_observations']}、观测变化 {s['same_vault_observed_rate_changes']}。变化文件 rate_changes.json；block gaps 不插值。",f"同 tx Deposit/Withdraw {s['same_tx_deposit_withdraw_pairs']}；verified cashflow {s['verified_cashflow_n']}；经济样本 {s['economic_sample_n']}。Underlying/gas/token decimals/全 trace 缺证，不算 USD、不日化；缺 Transfer 不视为 0。",'','真实候选（逐条；金额均 raw uint256，未知 underlying 不跨 emitter 比价）：']
 for e in cand: lines.append(f"- {e['kind']} emitter={e['emitter']} tx={e['tx']} block={e['block']} assets={e['assets']} shares={e['shares']} owner={e['owner']} transfer={e['share_transfer_correlated']} ratio={e.get('rate_raw_assets_per_share','N/A')} status={e['status']}")
 lines += ['',f"DEGENERATE {s['counts'].get('degenerate',0)}；分母为零或份额为零时排除总判。外部已知部署/ABI：无法折算，原因是仓库本轮有限路径检索未找到与候选 emitter 对应的可信 ERC4626 deployment/ABI。",f"源哈希与产物清单：out/r045j/data/manifest.json；摘要、block ranges、gaps、CSV、JSON、stdout 同目录。代码 SHA256 {manifest['analyzer_sha256']}；输入 SHA256 见 manifest。",'命令：`python3 tools/r045j_vault_analysis.py > out/r045j/data/commands_stdout.txt`；测试：`python3 -m pytest -q tests/test_r045j_vault_analysis.py`。']
 (ROOT/'ops/t2/liq/REPORT-R045j.md').write_text('\n'.join(lines)+'\n')
 print(json.dumps(s,indent=2,sort_keys=True),flush=True)
 manifest['artifact_sha256']['commands_stdout.txt']=sha(out/'commands_stdout.txt')
 (out/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
if __name__=='__main__':main()
