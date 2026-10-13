#!/usr/bin/env python3
"""Reproducible calculations for REPORT-NR-FLASH-FEASIBILITY.md."""
import json, glob, os, collections, hashlib
DATA='/Volumes/My Passport/onchain-research-data/nevm/nrf'
# Some deployments use a mounted volume whose path includes Local-Migrations; accept the documented location.
if not os.path.isdir(DATA): DATA='/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/nrf'
WORK=os.path.dirname(__file__)
CHAIN_FILES={'137':['poly'],'369':['pulse'],'8453':['base0909','base1011','base1012'],'5042':['arc'],'999':['hl'],'143':['mon']}
NAMES={'137':'Polygon','369':'PulseChain','8453':'Base','5042':'Arc','999':'HyperEVM','143':'Monad'}
raw=[]
for line in open(os.path.join(WORK,'rpc_evidence.jsonl'),errors='replace'):
 try: raw.append(json.loads(line))
 except Exception: pass
# Use intact evidence rows; explicitly note corrupted/interleaved rows in report.
valid={str(x['chain_id']):x for x in raw}
def okres(call): return call.get('response',{}).get('result')
def get_code_result(e,addr):
 return next((okres(c) for c in e.get('calls',[]) if c['method']=='eth_getCode' and c['params'][0].lower()==addr.lower()),None)
def call_result(e,to,selector):
 return next((okres(c) for c in e.get('calls',[]) if c['method']=='eth_call' and c['params'][0].get('to','').lower()==to.lower() and c['params'][0].get('data','').lower()==selector.lower()),None)
VAULT='0xba12222222228d8ba445958a75a0704d566bf2c8'; MORPHO='0xbbbbbbbbbbb9cc5e90e3b3af64bdaf62c37eeffcb'; AAVE='0x794a61358d6845594f94dc1db02a252b5b4814ad'
def inthex(x):
 try:return int(x,16)
 except:return None
sources={}
for cid,e in valid.items():
 s={}
 vaultcode=get_code_result(e,VAULT); col=call_result(e,VAULT,'0xd2946c2b')
 collector=('0x'+col[-40:]).lower() if isinstance(col,str) and len(col)>=42 else None
 colcode=get_code_result(e,collector) if collector else None
 fee=call_result(e,collector,'0xd877845c') if collector else None
 s['balancer']={'verified':bool(vaultcode and vaultcode!='0x' and collector and colcode and colcode!='0x' and inthex(fee) is not None),'collector':collector,'fee_raw':inthex(fee),'address':VAULT}
 mc=get_code_result(e,MORPHO); md=call_result(e,MORPHO,'0x3644e515')
 s['morpho']={'verified':bool(mc and mc!='0x' and isinstance(md,str) and len(md)>=66),'address':MORPHO,'fee_raw':0}
 ac=get_code_result(e,AAVE); ap=call_result(e,AAVE,'0x074b2e43')
 s['aave']={'verified':bool(ac and ac!='0x' and inthex(ap) is not None and 0<=inthex(ap)<=10000),'address':AAVE,'premium_raw':inthex(ap)}
 s['balances']={}
 for c in e.get('calls',[]):
  if c['method']=='eth_call' and c['params'][0].get('data','').startswith('0x70a08231'):
   token=c['params'][0]['to'].lower(); holder='0x'+c['params'][0]['data'][-40:].lower(); val=inthex(okres(c))
   s['balances'][token+'@'+holder]=val
 sources[cid]=s
results={}
for cid,prefixes in CHAIN_FILES.items():
 files=[]; rows=[]; metas=[]
 for pre in prefixes:
  cf=os.path.join(DATA,pre+'_cyclic_txs.json'); rf=os.path.join(DATA,pre+'_result.json')
  if not os.path.isfile(cf) or not os.path.isfile(rf): continue
  files += [cf,rf]; rows.extend(json.load(open(cf))); metas.append(json.load(open(rf)))
 if len(metas)!=len(prefixes): results[cid]={'missing':True,'expected':prefixes,'found':len(metas)}; continue
 validrows=[r for r in rows if not r.get('suspect') and not r.get('lp_op')]
 gas=[float(r['gas_native']) for r in validrows if r.get('gas_native') is not None]
 secs=sum(float(m['window']['seconds']) for m in metas if m.get('window',{}).get('seconds'))
 n=len(validrows); avg=sum(gas)/len(gas) if gas else None; daily=n/secs*86400 if secs else None
 fail=sum(float(m['m10_same_signer_failed_receipt_count']) for m in metas if m.get('m10_same_signer_failed_receipt_count') is not None) if all('m10_same_signer_failed_receipt_count' in m for m in metas) else None
 fr=fail/n if fail is not None and n else None
 price=sum(float(m['native_price_usd']) for m in metas)/len(metas) if all(m.get('native_price_usd') is not None for m in metas) else None
 gasfloats={}
 for sh in (.05,.15):
  nat=avg*(daily*sh)*(1+fr)*7 if None not in (avg,daily,fr) else None
  gasfloats[str(int(sh*100))]={'native':nat,'usd':nat*price if nat is not None and price is not None else None}
 token_counts=collections.Counter(); pos_tx_count=collections.Counter(); pool_types=collections.Counter(); pools=collections.defaultdict(collections.Counter); catA=0; catAtokens=collections.Counter(); unknownv2=0
 ss=sources.get(cid,{})
 for r in validrows:
  pos=r.get('pos') or {}; toks={str(k).lower() for k in pos};
  for t in toks: token_counts[t]+=1;pos_tx_count[t]+=1
  types=r.get('types') or []; ps=r.get('pools') or []
  for t,pool in zip(types,ps): pool_types[str(t)]+=1;pools[str(t)][str(pool).lower()]+=1
  hasA=False
  for token in toks:
   for sname,entry in [('balancer',ss.get('balancer',{})),('morpho',ss.get('morpho',{})),('aave',ss.get('aave',{}))]:
    holder=entry.get('address','').lower()
    if entry.get('verified') and ss.get('balances',{}).get(token+'@'+holder,0)>0: hasA=True;catAtokens[token]+=1
  if hasA: catA+=1
  if not hasA: unknownv2+=1
 results[cid]={'files':files,'source_verification':ss,'eligible_cycles':n,'gas_rows':len(gas),'avg_gas_native':avg,'window_seconds':secs,'cycles_per_day':daily,'failed_receipt_count':fail,'failure_ratio':fr,'native_symbol':metas[0].get('native_symbol'),'native_price_usd_avg':price,'gas_float_7d':gasfloats,'major_source_candidate_cycles':catA,'major_source_candidate_share':catA/n if n else None,'major_source_candidate_tokens':dict(catAtokens),'candidate_other_or_unknown_cycles':unknownv2,'profit_token_tx_counts':dict(token_counts.most_common(30)),'pool_type_occurrences':dict(pool_types),'pool_examples':{t:c.most_common(2) for t,c in pools.items()},'input_sha256':{os.path.basename(f):hashlib.sha256(open(f,'rb').read()).hexdigest() for f in files}}
json.dump({'method':'eligible = not suspect and not lp_op; average gas over available gas_native; Base windows pooled by total eligible rows and seconds; share fields are only verified-token/source-balance candidate upper bounds, not proven atomic compatibility','rpc_valid_rows':{k:{'calls':len(v.get('calls',[])),'stop':v.get('stopped_403_429')} for k,v in valid.items()},'chains':results},open(os.path.join(WORK,'analysis.json'),'w'),indent=2)
print(json.dumps(results,indent=2))
