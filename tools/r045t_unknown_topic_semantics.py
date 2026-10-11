#!/usr/bin/env python3
"""Offline local-signature/layout screening for the frozen R045s top-20."""
from __future__ import annotations
import argparse, csv, hashlib, importlib.util, json, re
from collections import Counter, defaultdict
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
S=ROOT/'out/r045s/data'
BASE=Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis')
CACHES=[BASE/'fleet_revenue_20261004/rpc_cache.jsonl',BASE/'fleet_tactics_20261004/rpc_cache.jsonl']
REGISTRY=BASE/'fleet_revenue_20261004/tools/registry_compact.json'
def sha_bytes(b): return hashlib.sha256(b).hexdigest()
def sha(path): return sha_bytes(Path(path).read_bytes())
def load_keccak():
 p=ROOT/'tools/onchain_research/evm_arb_census.py';sp=importlib.util.spec_from_file_location('r045t_keccak',p);m=importlib.util.module_from_spec(sp);sp.loader.exec_module(m);return m.keccak256
KECCAK=load_keccak()
def topic(sig): return '0x'+KECCAK(sig.encode()).hex()

def canonical_type(arg):
 t=arg.get('type','')
 if not t.startswith('tuple'): return t
 suffix=t[5:]
 return '('+','.join(canonical_type(x) for x in arg.get('components',[]))+')'+suffix

def scan_local_sources(root=ROOT):
 found=defaultdict(list)
 excluded=('/secrets/','/rpc_raw/','/target/','/.git/','/node_modules/','/vendor/')
 for p in root.rglob('*'):
  if not p.is_file() or any(x in ('/'+str(p.relative_to(root)).replace('\\','/')) for x in ()): continue
  rel='/'+str(p.relative_to(root)).replace('\\','/')
  is_research_signature=p.suffix.lower()=='.py' and (rel.lower().startswith('/tools/onchain_research/') or re.fullmatch(r'/tools/r0(?:44|45)[^/]*\.py',rel.lower()))
  if any(x in rel.lower() for x in excluded) or (p.suffix.lower() not in ('.sol','.json') and not is_research_signature): continue
  try: raw=p.read_bytes(); txt=raw.decode('utf-8')
  except (OSError,UnicodeError): continue
  digest=sha_bytes(raw)
  if p.suffix.lower()=='.sol':
   # Solidity event declaration (including multiline declarations); parse parameter tuple.
   for m in re.finditer(r'\bevent\s+([A-Za-z_]\w*)\s*\((.*?)\)\s*(?:anonymous\s*)?;',txt,re.S):
    args=[]; valid=True
    for part in split_args(m.group(2)):
     toks=part.strip().split()
     if not toks: continue
     typ=toks[0]; indexed='indexed' in toks[1:]
     if typ in ('memory','calldata','storage','payable') or typ.startswith('mapping'): valid=False;break
     args.append({'type':typ,'indexed':indexed})
    if valid:
     sig=m.group(1)+'('+','.join(canonical_type(a) for a in args)+')'
     line=txt.count('\n',0,m.start())+1
     found[topic(sig)].append({'signature':sig,'path':str(p.relative_to(root)),'line':line,'sha256':digest,'kind':'SOLIDITY_EVENT','indexed':[a['indexed'] for a in args],'layout_known':True})
  elif p.suffix.lower()=='.json':
   try: obj=json.loads(txt)
   except Exception: continue
   entries=obj if isinstance(obj,list) else obj.get('abi') if isinstance(obj,dict) else None
   if not isinstance(entries,list): continue
   for e in entries:
    if not isinstance(e,dict) or e.get('type')!='event' or not isinstance(e.get('inputs'),list): continue
    args=e['inputs']; sig=e.get('name','')+'('+','.join(canonical_type(a) for a in args)+')'
    if not re.fullmatch(r'[A-Za-z_]\w*\(.*\)',sig): continue
    # Locate the event entry in pretty or compact ABI JSON; retain file line provenance.
    event_name=re.escape(e.get('name',''))
    line_match=re.search(r'"type"\s*:\s*"event"[\s\S]{0,2048}?"name"\s*:\s*"'+event_name+r'"',txt)
    source_line=(txt.count('\n',0,line_match.start())+1) if line_match else 1
    found[topic(sig)].append({'signature':sig,'path':str(p.relative_to(root)),'line':source_line,'sha256':digest,'kind':'ABI_JSON','indexed':[a.get('indexed') if isinstance(a.get('indexed'),bool) else None for a in args],'layout_known':all(isinstance(a.get('indexed'),bool) for a in args),'inputs':args})
  else:
   # Research signature literals are signature-only evidence; indexed layout stays unknown.
   for m in re.finditer(r"['\"]([A-Za-z_]\w*\((?:[A-Za-z0-9_,()[\]]*)\))['\"]",txt):
    sig=m.group(1)
    if not re.fullmatch(r'[A-Za-z_]\w*\((?:(?:address|bool|string|bytes(?:[1-9]|[12][0-9]|3[0-2])?|u?int(?:8|16|24|32|40|48|56|64|72|80|88|96|104|112|120|128|136|144|152|160|168|176|184|192|200|208|216|224|232|240|248|256)?)(?:\[\d*\])?(?:,(?:address|bool|string|bytes(?:[1-9]|[12][0-9]|3[0-2])?|u?int(?:8|16|24|32|40|48|56|64|72|80|88|96|104|112|120|128|136|144|152|160|168|176|184|192|200|208|216|224|232|240|248|256)?)(?:\[\d*\])?)*)?\)',sig): continue
    line=txt.count('\n',0,m.start())+1
    found[topic(sig)].append({'signature':sig,'path':str(p.relative_to(root)),'line':line,'sha256':digest,'kind':'RESEARCH_SIGNATURE_LITERAL','indexed':None,'layout_known':False})
 return found

def split_args(s):
 out=[]; start=0; depth=0
 for i,c in enumerate(s):
  if c in '([': depth+=1
  elif c in ')]': depth-=1
  elif c==',' and depth==0: out.append(s[start:i]);start=i+1
 if s[start:].strip(): out.append(s[start:])
 return out

def validate_log(log, tx, block, bh, ti, li):
 return (str(log.get('transactionHash','')).lower()==tx.lower() and str(log.get('blockHash','')).lower()==bh.lower() and int(log.get('blockNumber','-1'),0)==int(block) and int(log.get('transactionIndex','-1'),0)==int(ti) and int(log.get('logIndex','-1'),0)==int(li) and log.get('removed') is not True and isinstance(log.get('topics'),list) and isinstance(log.get('data'),str) and bool(re.fullmatch(r'0x(?:[0-9a-fA-F]{2})*',log['data'])))

def receipt_payload_match(receipt_log, candidate):
 keys=('address','topics','data','transactionHash','blockNumber','blockHash','transactionIndex','logIndex','removed')
 return all(receipt_log.get(k)==candidate.get(k) for k in keys)

def abi_decode(log, abi):
 """Strict bounded static ABI decoder; dynamic types are intentionally unsupported."""
 if not isinstance(abi,dict) or not isinstance(abi.get('inputs'),list) or any(not isinstance(a,dict) or not isinstance(a.get('type'),str) for a in abi['inputs']): return None,'MALFORMED_ABI'
 types=[canonical_type(a) for a in abi['inputs']]; indexed=[a.get('indexed') for a in abi['inputs']]
 if any(not isinstance(x,bool) for x in indexed): return None,'UNKNOWN_INDEXED_LAYOUT'
 ts=log.get('topics',[])
 if not ts or len(ts)!=1+sum(indexed): return None,'TOPIC_ARITY'
 words=[x[2:] for x in ts[1:]]; data=log.get('data','')[2:]
 if len(data)%64: return None,'DATA_WORD_ALIGNMENT'
 dwords=[data[i:i+64] for i in range(0,len(data),64)]; wi=di=0; decoded=[]; dynamic_ends=[]
 for typ,ix in zip(types,indexed):
  if ix:
   word=words[wi];wi+=1
  else:
   if di>=len(dwords): return None,'DATA_ARITY'
   word=dwords[di];di+=1
  try:
   if typ in ('bytes','string'):
    if ix: return None,'INDEXED_DYNAMIC_HASH_ONLY'
    offset=int(word,16)
    head_words=sum(not x for x in indexed)
    if offset%32 or offset<32*head_words or offset+32>len(data)//2: return None,'DYNAMIC_OFFSET_BOUNDS'
    start=offset*2; size=int(data[start:start+64],16); payload_start=start+64; padded=((size+31)//32)*32
    if payload_start+padded*2>len(data): return None,'DYNAMIC_LENGTH_BOUNDS'
    payload=data[payload_start:payload_start+size*2]; padding=data[payload_start+size*2:payload_start+padded*2]
    if any(c!='0' for c in padding): return None,'DYNAMIC_PADDING'
    dynamic_ends.append((offset,offset+32+padded))
    value=bytes.fromhex(payload).decode('utf-8') if typ=='string' else '0x'+payload
   else: value=decode_word(typ,word)
  except ValueError as e:return None,str(e)
  decoded.append(value)
 if dynamic_ends:
  if len({a for a,b in dynamic_ends})!=len(dynamic_ends) or max(b for a,b in dynamic_ends)!=len(data)//2: return None,'DYNAMIC_BOUNDS_OR_TRAILING_DATA'
  ordered=sorted(dynamic_ends)
  if any(ordered[i][1]>ordered[i+1][0] for i in range(len(ordered)-1)): return None,'DYNAMIC_OVERLAP'
 elif di!=len(dwords): return None,'TRAILING_DATA_WORDS'
 return decoded,None

def classify_sources(topic0, sources):
 candidates=list(sources.get(topic0,[])); layouts={tuple(x.get('indexed',[])) for x in candidates if x.get('layout_known')}
 if len(layouts)>1: return 'AMBIGUOUS_LAYOUT',candidates
 if not candidates: return 'NO_MATCH',[]
 if any(x.get('kind')=='ABI_JSON' and x.get('layout_known') for x in candidates): return 'LOCAL_ABI_LAYOUT_MATCH',candidates
 return 'LOCAL_SIGNATURE_ONLY',candidates

def source_digest_ok(path, expected):
 try: return sha(path)==expected
 except OSError: return False

def judgment(eligible_groups, matched_events):
 if eligible_groups<3: return 'DEGENERATE_EXCLUDED'
 return 'LOCAL_SIGNATURE_COVERAGE_FOUND' if matched_events else 'NO_LOCAL_SIGNATURE_MATCH'

def decode_word(t,w):
 n=int(w,16)
 if t=='address':
  if n>>160: raise ValueError('ADDRESS_PADDING')
  return '0x'+w[-40:]
 if t=='bool':
  if n not in (0,1): raise ValueError('BOOL_VALUE')
  return bool(n)
 if t.startswith('uint'):
  bits=int(t[4:] or '256')
  if bits<8 or bits>256 or bits%8 or n >= 1<<bits: raise ValueError('UINT_RANGE_OR_PADDING')
  return n
 if t.startswith('int'):
  bits=int(t[3:] or '256')
  if bits<8 or bits>256 or bits%8: raise ValueError('INT_WIDTH')
  signed=n-(1<<256) if n>>255 else n
  lo=-(1<<(bits-1));hi=(1<<(bits-1))-1
  if not lo<=signed<=hi: raise ValueError('INT_SIGN_PADDING')
  return signed
 if t=='bytes32': return '0x'+w
 if re.fullmatch(r'bytes(?:[1-9]|[12][0-9]|3[0-2])',t):
  size=int(t[5:]);
  if any(c!='0' for c in w[size*2:]): raise ValueError('BYTES_PADDING')
  return '0x'+w[:size*2]
 raise ValueError('UNSUPPORTED_OR_DYNAMIC_TYPE:'+t)

def verify_inputs(s_input=S,caches=CACHES,registry=REGISTRY):
 s_input=Path(s_input); manifest=json.loads((s_input/'root_manifest.json').read_text()); referenced=[s_input/'top20.json',s_input/'groups.json',s_input/'summary.json',s_input/'raw3.json']
 for p in referenced:
  want=manifest.get(str(p.relative_to(ROOT))) if p.is_relative_to(ROOT) else manifest.get(p.name)
  if want!=sha(p): raise ValueError('S_MANIFEST_SHA_MISMATCH:'+str(p))
 summary=json.loads((s_input/'summary.json').read_text())
 for p in caches:
  want=summary['inputs'].get(str(p))
  if not want or sha(p)!=want: raise ValueError('CACHE_SHA_MISMATCH:'+str(p))
 if sha(registry)!=summary['registry']['sha256']: raise ValueError('REGISTRY_SHA_MISMATCH:'+str(registry))
 return summary

def same_tx_swap_counts(caches=CACHES):
 """Receipt identity join over the two frozen caches; conflicting variants are excluded."""
 p=ROOT/'tools/r045s_unknown_event_census.py';sp=importlib.util.spec_from_file_location('r045t_s_reader',p);m=importlib.util.module_from_spec(sp);sp.loader.exec_module(m)
 records,_,_=m.load_records(caches); by_tx=defaultdict(list)
 swap_topics={topic('Swap(address,uint256,uint256,uint256,uint256,address)'),topic('Swap(address,address,int256,int256,uint160,uint128,int24)'),topic('Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)'),topic('Swap(bytes32,address,address,uint256,uint256)')}
 for receipt,src,kind in records:
  if not isinstance(receipt,dict): continue
  tx=str(receipt.get('transactionHash','')).lower(); bn=m.num(receipt.get('blockNumber')); bh=str(receipt.get('blockHash','')).lower(); ti=m.num(receipt.get('transactionIndex'))
  if not re.fullmatch(r'0x[0-9a-f]{64}',tx) or bn is None or not re.fullmatch(r'0x[0-9a-f]{64}',bh) or ti is None: continue
  original=receipt.get('logs',[])
  if not isinstance(original,list): continue
  valid=[l for l in original if isinstance(l,dict) and m.num(l.get('logIndex')) is not None and m.valid_identity(l,tx,bn,bh,ti) and all(isinstance(t,str) and re.fullmatch(r'0x[0-9a-fA-F]{64}',t) for t in (l.get('topics') or [])) and bool(re.fullmatch(r'0x(?:[0-9a-fA-F]{2})*',l.get('data','')))]
  if len(valid)!=len(original): continue
  by_tx[tx].append((receipt,src,valid))
 joined=defaultdict(lambda:{'events':0,'txs':set(),'swap_txs':set(),'samples':[]})
 for tx,variants in by_tx.items():
  if len({json.dumps(r,sort_keys=True,separators=(',',':')) for r,_,_ in variants})!=1: continue
  # Any status or payload disagreement quarantines the entire transaction, including success/failure variants.
  if len({str(r.get('status')) for r,_,_ in variants}) != 1 or str(variants[0][0].get('status')) not in ('0x1','1',1): continue
  _,src,logs=variants[0]; has_swap=any((l.get('topics') or [None])[0].lower() in swap_topics for l in logs if l.get('topics'))
  for log in logs:
   ts=log.get('topics') or []
   if not ts: continue
   row=joined[(str(log.get('address','')).lower(),str(ts[0]).lower())];row['events']+=1;row['txs'].add(tx)
   if has_swap: row['swap_txs'].add(tx)
   if len(row['samples'])<2: row['samples'].append({'transactionHash':tx,'blockNumber':log.get('blockNumber'),'blockHash':log.get('blockHash'),'transactionIndex':log.get('transactionIndex'),'logIndex':log.get('logIndex'),'emitter':log.get('address'),'topics':ts,'data':log.get('data'),'receipt_source_path':src['path'],'receipt_source_line':src['line'],'receipt_source_line_sha256':src['line_sha256'],'same_tx_known_swap':has_swap})
 return joined

def run(out,source_root=ROOT,s_input=S,caches=CACHES,registry=REGISTRY,source_pins=None):
 source_root=Path(source_root); s_input=Path(s_input); caches=[Path(x) for x in caches]; registry=Path(registry)
 frozen=verify_inputs(s_input,caches,registry); top=json.loads((s_input/'top20.json').read_text()); sources=scan_local_sources(source_root); groups=json.loads((s_input/'groups.json').read_text()); bykey={tuple(x['key']):x for x in groups}; raw3=json.loads((s_input/'raw3.json').read_text()); rawby={tuple(x['group']):x for x in raw3}; joined=same_tx_swap_counts(caches)
 for pin,expected in (source_pins or {}).items():
  if not source_digest_ok(pin,expected): raise ValueError('SOURCE_SHA_MISMATCH:'+str(pin))
 results=[]
 for i,g in enumerate(top,1):
  pair=tuple(g['key']); topic0=pair[1]; level,candidates=classify_sources(topic0,sources); indexed_layouts={tuple(x['indexed']) for x in candidates if x['layout_known']}; ambiguous=level=='AMBIGUOUS_LAYOUT'; sigs=sorted({x['signature'] for x in candidates})
  grp=bykey.get(pair,g); raw=rawby.get(pair)
  join=joined.get(pair,{'events':0,'txs':set(),'swap_txs':set(),'samples':[]})
  decode_candidate=next((c for c in candidates if c.get('kind')=='ABI_JSON' and c.get('layout_known')),None) if level=='LOCAL_ABI_LAYOUT_MATCH' else None
  decoded=0; undecoded=grp['events']; decoded_shapes=[]
  if decode_candidate and join['samples']:
   for sm in join['samples']:
    log={k:sm[k] for k in ('transactionHash','blockNumber','blockHash','transactionIndex','logIndex','topics','data')}; log['removed']=False
    parsed,err=abi_decode(log,{'inputs':decode_candidate['inputs']})
    if err is None: decoded+=1; decoded_shapes.append(parsed)
   undecoded=max(0,grp['events']-decoded)
  results.append({'rank':i,'emitter':pair[0],'topic0':topic0,'events':grp['events'],'unique_txs':grp['unique_txs'],'observed_blocks':grp['unique_blocks'],'match_level':level,'source_binding_status':'PRIMARY_UNKNOWN','signatures':sigs,'sources':candidates,'layout_status':'AMBIGUOUS_LAYOUT' if ambiguous else ('KNOWN' if indexed_layouts else 'UNKNOWN'),'decoded_shape_count':decoded,'decoded_shapes':decoded_shapes,'undecoded_count':undecoded,'swap_same_tx_unique_txs':len(join['swap_txs']),'swap_same_tx':bool(join['swap_txs']),'receipt_join_status':'JOINED' if join['events']==grp['events'] else 'JOIN_CARDINALITY_MISMATCH','joined_event_count':join['events'],'joined_tx_count':len(join['txs']),'samples':join['samples'],'sample':raw or (join['samples'][0] if join['samples'] else None)})
 event_n=sum(x['events'] for x in results); matched_events=sum(x['joined_event_count'] for x in results if x['match_level'] not in ('NO_MATCH','AMBIGUOUS_LAYOUT')); txs=sum(x['unique_txs'] for x in results); matched_tx_keys=set()
 for x in results:
  g=bykey.get((x['emitter'],x['topic0']),{})
  if x['match_level'] not in ('NO_MATCH','AMBIGUOUS_LAYOUT'): matched_tx_keys.update(joined.get((x['emitter'],x['topic0']),{'txs':set()})['txs'])
 total_tx_keys=set()
 for x in results: total_tx_keys.update(joined.get((x['emitter'],x['topic0']),{'txs':set()})['txs'])
 eligible=sum(x['unique_txs']>=3 for x in results); degenerate=eligible<3
 verdict=judgment(eligible,matched_events)
 if verdict=='LOCAL_SIGNATURE_COVERAGE_FOUND' and not any(any(s.get('kind')=='ABI_JSON' and s.get('layout_known') for s in x['sources']) for x in results): verdict='LOCAL_SIGNATURE_ONLY_COVERAGE_FOUND'
 out=Path(out);out.mkdir(parents=True,exist_ok=True)
 fields=['rank','emitter','topic0','events','unique_txs','observed_blocks','match_level','source_binding_status','signatures','layout_status','decoded_shape_count','undecoded_count','swap_same_tx_unique_txs','swap_same_tx','receipt_join_status']
 with (out/'groups.csv').open('w',newline='') as f:
  w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
  for x in results:w.writerow({k:json.dumps(x[k],sort_keys=True) if isinstance(x[k],(list,dict)) else x[k] for k in fields})
 total_groups=len(results)
 (out/'groups.json').write_text(json.dumps(results,indent=2,sort_keys=True)+'\n')
 (out/'missing_evidence.json').write_text(json.dumps({'primary_abi':'UNKNOWN','deployed_emitter_binding':'UNKNOWN','economic_netflow':'UNKNOWN; no complete token balances, net gas, prices or trace','abi_layouts_missing':[{'emitter':x['emitter'],'topic0':x['topic0']} for x in results if x['match_level']!='LOCAL_ABI_LAYOUT_MATCH'],'source_binding_counts':{'CANDIDATE_SOURCE_BINDING':0,'PRIMARY_UNKNOWN':total_groups}},indent=2,sort_keys=True)+'\n')
 chosen_raw=[x for x in results if x['sample'] and x['match_level'] not in ('NO_MATCH','AMBIGUOUS_LAYOUT')]
 chosen_raw += [x for x in results if x['sample'] and x['match_level'] in ('NO_MATCH','AMBIGUOUS_LAYOUT')]
 (out/'raw3.json').write_text(json.dumps(chosen_raw[:3],indent=2,sort_keys=True)+'\n')
 source_index=[]
 for topic0,items in sorted(sources.items()):
  if any(x['topic0']==topic0 for x in results):
   for x in items: source_index.append({'topic0':topic0,**x})
 (out/'catalogue_source_sha.json').write_text(json.dumps(source_index,indent=2,sort_keys=True)+'\n')
 matched_groups=sum(x['match_level'] not in ('NO_MATCH','AMBIGUOUS_LAYOUT') for x in results)
 summary={'code_test_sha256':{str(ROOT/'tools/r045t_unknown_topic_semantics.py'):sha(ROOT/'tools/r045t_unknown_topic_semantics.py'),str(ROOT/'tests/test_r045t_unknown_topic_semantics.py'):sha(ROOT/'tests/test_r045t_unknown_topic_semantics.py')},'input_sha256':{str(p.relative_to(ROOT)):sha(p) for p in [S/'top20.json',S/'groups.json',S/'summary.json',S/'raw3.json',S/'root_manifest.json']},'cache_sha256':{str(p):sha(p) for p in CACHES},'registry_sha256':{str(REGISTRY):sha(REGISTRY)},'source_sha256':{str(ROOT/x['path']):x['sha256'] for x in source_index},'top20_groups':total_groups,'eligible_groups_n_ge_3':eligible,'degenerate':degenerate,'excluded_from_total_judgment':degenerate,'events':event_n,'matched_events':matched_events,'event_signature_coverage':None if not event_n else matched_events/event_n,'group_tx_counts_sum_not_unique':txs,'unique_tx_count_across_groups':len(total_tx_keys),'matched_unique_tx_count':len(matched_tx_keys),'tx_signature_coverage':None if not total_tx_keys else len(matched_tx_keys)/len(total_tx_keys),'matched_groups':matched_groups,'match_levels':dict(Counter(x['match_level'] for x in results)),'decoded_shapes':sum(x['decoded_shape_count'] for x in results),'undecoded_events':sum(x['undecoded_count'] for x in results),'swap_same_tx':'receipt identity joined per emitter/topic group','source_binding':'UNKNOWN; local source files do not prove deployed emitter identity','primary_abi_or_deployment':'UNKNOWN','conclusion':f"{verdict}: matched_events={matched_events}/{event_n}; matched_unique_txs={len(matched_tx_keys)}/{len(total_tx_keys)}; matched_groups={matched_groups}/{total_groups}; eligible_groups={eligible}/20",'negative_conclusion_acceptable_and_expected':True,'missing_evidence':['primary deployed ABI/code/address proof absent','no complete balances/net gas/prices/traces; economic meaning UNKNOWN']}
 (out/'summary.json').write_text(json.dumps(summary,indent=2,sort_keys=True)+'\n')
 (out/'stdout.txt').write_text(json.dumps({'conclusion':summary['conclusion'],'match_levels':summary['match_levels'],'events':event_n,'unique_txs':len(total_tx_keys),'groups':total_groups},sort_keys=True)+'\n')
 evidence=[out/'groups.csv',out/'groups.json',out/'raw3.json',out/'catalogue_source_sha.json',out/'missing_evidence.json',out/'summary.json',out/'stdout.txt']
 (out/'output_sha256.json').write_text(json.dumps({p.name:sha(p) for p in evidence},indent=2,sort_keys=True)+'\n')
 print((out/'stdout.txt').read_text().strip());return summary
if __name__=='__main__':
 ap=argparse.ArgumentParser();ap.add_argument('--out',default=str(ROOT/'out/r045t/data'));ap.add_argument('--source-root',default=str(ROOT));ap.add_argument('--s-input',default=str(S));ap.add_argument('--registry',default=str(REGISTRY));ap.add_argument('--cache',action='append');a=ap.parse_args();run(a.out,a.source_root,a.s_input,a.cache or CACHES,a.registry)
