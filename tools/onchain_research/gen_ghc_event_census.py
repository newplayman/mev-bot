#!/usr/bin/env python3
"""Bounded GH Swap-event range census with immutable RPC evidence and offline replay."""
from __future__ import annotations
import argparse, fcntl, hashlib, json, os, sys, time, urllib.error, urllib.request, uuid
from pathlib import Path
from datetime import datetime, timezone

ROOT=Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path: sys.path.insert(0,str(ROOT))
from tools.onchain_research.keccak_topic import keccak256

DATA=Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/gh_rh_incumbent')
MANIFEST=DATA/'final-repair/repair-out8/manifest.json'
OUT=DATA/'ghc_event_census/final-out'
LEGACY_OUT=DATA/'ghc_event_census/out'
BUDGET=DATA/'range-budget/journal.jsonl'
LOCK=DATA/'home-node-task.lock'
ENDPOINT='http://192.168.3.111:8547'
EXPECTED_MANIFEST='ddf7b9d61959dca8c0618e1c8c5685ec720093672506efb05183ba9eb4fa310f'
DEADLINE_UTC='2026-10-11T08:30:37.963205+00:00'
LIMIT_REQ=3000; LIMIT_BYTES=2*1024**3; MAX_BODY=64*1024**2
SIGS={'v2':'Swap(address,uint256,uint256,uint256,uint256,address)', 'v3_family':'Swap(address,address,int256,int256,uint160,uint128,int24)', 'pancake_v3_type':'Swap(address,address,int256,int256,uint160,uint128,int24,uint128,uint128)', 'v4_type':'Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)'}
TOPICS={k:'0x'+keccak256(v.encode()).hex() for k,v in SIGS.items()}
LEGACY_SOURCE_SHA='8429af9ad780bf48008751e2143c5f1e146a91f17d4d55ca51e2e6c6d0c6df32'
BASELINE_REQUESTS=449; BASELINE_BYTES=8509401
LEGACY_QUERY_TOPICS=[TOPICS['v2'],TOPICS['v3_family'],TOPICS['v4_type']]
QUERY_TOPICS=[TOPICS['v2'],TOPICS['v3_family'],TOPICS['pancake_v3_type'],TOPICS['v4_type']]
def sha(b): return hashlib.sha256(b).hexdigest()
def canon(x): return json.dumps(x,sort_keys=True,separators=(',',':')).encode()
def utc(): return datetime.now(timezone.utc).isoformat()
def append(path,row):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('ab') as f: f.write(canon(row)+b'\n'); f.flush(); os.fsync(f.fileno())
def readrows(path):
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()] if path.exists() else []
def init_budget():
    BUDGET.parent.mkdir(parents=True,exist_ok=True)
    if not BUDGET.exists():
        append(BUDGET,{'type':'baseline','requests':449,'bytes':8509401,'manifest_sha256':EXPECTED_MANIFEST,'provenance':'conservative known prior 426 plus 3 unlogged claimed; cumulative baseline'})
def budget_totals():
    rows=readrows(BUDGET); req=0; baseline_bytes=0; reserves={}; completions={}
    for r in rows:
        if r.get('type')=='baseline': req+=int(r['requests']); baseline_bytes+=int(r['bytes'])
        elif r.get('type')=='reserve':
            rid=r['request_id']
            if rid in reserves: raise ValueError('duplicate request id in shared budget')
            reserves[rid]=int(r.get('reserve_bytes',r.get('reserved_bytes',0))); req+=1
        elif r.get('type')=='complete':
            rid=r['request_id']
            if rid in completions: raise ValueError('duplicate budget completion')
            if rid not in reserves: raise ValueError('completion without reservation')
            if int(r.get('reserved_bytes',reserves[rid]))!=reserves[rid]: raise ValueError('budget reservation mismatch')
            actual=int(r['actual_bytes'])
            if actual<0 or actual>reserves[rid]: raise ValueError('actual bytes outside reservation')
            completions[rid]=actual
    return req, baseline_bytes+sum(completions.get(rid,reserved) for rid,reserved in reserves.items())
def reserve_budget(rid,out):
    with BUDGET.open('a+') as bf:
        fcntl.flock(bf,fcntl.LOCK_EX); reqs,nbytes=budget_totals()
        if reqs>=LIMIT_REQ or nbytes+MAX_BODY>LIMIT_BYTES: return False
        append(BUDGET,{'type':'reserve','request_id':rid,'reserve_bytes':MAX_BODY,'utc':utc(),'run_id':out.name})
        return True
def valid_log(x,lo,hi):
    try:
        bn=int(x['blockNumber'],16); ix=int(x['logIndex'],16); tx=x['transactionHash'].lower(); bh=x['blockHash'].lower(); addr=x['address'].lower(); ts=[t.lower() for t in x['topics']]; data=x['data'].lower()
        if not lo<=bn<=hi or x.get('removed') is not False or len(tx)!=66 or len(bh)!=66 or len(addr)!=42 or not ts or any(len(t)!=66 for t in ts): return None
        if any(c not in '0123456789abcdef' for c in tx[2:]+bh[2:]+addr[2:]+''.join(t[2:] for t in ts)) or not data.startswith('0x') or len(data)%2 or any(c not in '0123456789abcdef' for c in data[2:]): return None
        int(x['transactionIndex'],16)
        topic=ts[0]; kind=next((k for k,v in TOPICS.items() if v==topic),None)
        if kind is None: return None
        if kind=='v2' and (len(ts)!=3 or len(data)!=258): return None
        if kind=='v3_family' and (len(ts)!=3 or len(data)!=322): return None
        if kind=='pancake_v3_type' and (len(ts)!=3 or len(data)!=450): return None
        if kind=='v4_type' and (len(ts)!=3 or len(data)!=386 or len(data[2:])//64!=6): return None
        return {'blockHash':bh,'blockNumber':bn,'transactionHash':tx,'transactionIndex':int(x['transactionIndex'],16),'logIndex':ix,'address':addr,'topics':ts,'data':data,'removed':False,'topic_class':kind}
    except (ValueError,KeyError,TypeError): return None
def offline_replay(out=LEGACY_OUT, output_dir=None):
    """Validate immutable source evidence and write deterministic indexes separately."""
    dest=Path(output_dir) if output_dir else Path(out)
    if sha(MANIFEST.read_bytes())!=EXPECTED_MANIFEST: raise ValueError('frozen manifest tamper')
    rows=[r for lp in sorted((Path(out)/'ledger').glob('*.jsonl')) for r in readrows(lp)]
    byid={}; dispatched={}; completed={}
    for r in rows:
        rid=r.get('request_id')
        if not rid: raise ValueError('ledger row missing request id')
        if r.get('state')=='dispatched':
            if rid in dispatched: raise ValueError('duplicate dispatch id')
            dispatched[rid]=r
        elif r.get('state')=='complete':
            if rid in completed: raise ValueError('duplicate completion id')
            completed[rid]=r
        else: raise ValueError('unknown ledger state')
    man=json.loads(MANIFEST.read_text()); planned={(lo,hi):'|'.join(names) for lo,hi,names in intervals(man)}
    events={}; identity_request_ids={}; conflicts=set(); conflict_ids=set(); duplicate_count=0; rejected_log_count=0; request_evidence=[]; valid_requests=[]; anchor_results={}
    for rid,row in completed.items():
        if row.get('status')!=200: continue
        if rid in dispatched:
            pre=dispatched[rid]
            for field in ('method','window','span','params','params_sha256','request_body_sha256','source_sha256'):
                if field in pre and pre[field]!=row.get(field): raise ValueError('pre/post ledger mismatch '+rid+' '+field)
        method=row.get('method')
        if method=='eth_getLogs':
            if not isinstance(row.get('span'),list) or len(row['span'])!=2: raise ValueError('missing span '+rid)
            lo,hi=map(int,row['span'])
            if lo>hi or hi-lo+1>5000: raise ValueError('invalid ledger span '+rid)
            if (lo,hi) not in planned or row.get('window')!=planned[(lo,hi)]: raise ValueError('span/window does not match frozen scan plan '+rid)
            topics=LEGACY_QUERY_TOPICS if row.get('params') is None else QUERY_TOPICS
            params=[{'fromBlock':hex(lo),'toBlock':hex(hi),'topics':[topics]}]
            params_hash=sha(canon(params))
            bodyhash=sha(canon({'jsonrpc':'2.0','id':rid,'method':method,'params':params}))
            if row.get('params') is not None:
                if row['params']!=params: raise ValueError('params hash mismatch '+rid)
            elif row.get('source_sha256')!=LEGACY_SOURCE_SHA:
                raise ValueError('unbound legacy request source '+rid)
            if row.get('params_sha256')!=params_hash: raise ValueError('params hash mismatch '+rid)
            if row.get('request_body_sha256')!=bodyhash: raise ValueError('request body hash mismatch '+rid)
            request_evidence.append({'request_id':rid,'method':method,'span':[lo,hi],'window':row.get('window'),'params':params,'params_sha256':params_hash,'request_body_sha256':bodyhash,'request_body_provenance':'reconstructed-and-hash-proven' if row.get('params') is None else 'captured','source_sha256_at_dispatch':row.get('source_sha256')})
        elif method in ('eth_chainId','eth_getBlockByNumber'):
            if row.get('source_sha256')!=LEGACY_SOURCE_SHA: raise ValueError('unbound anchor source '+rid)
            params=[] if method=='eth_chainId' else [hex(man['head']['number']),False]
            if row.get('params_sha256')!=sha(canon(params)): raise ValueError('anchor params hash mismatch '+rid)
            if row.get('params') is not None and row['params']!=params: raise ValueError('anchor params mismatch '+rid)
            if row.get('request_body_sha256')!=sha(canon({'jsonrpc':'2.0','id':rid,'method':method,'params':params})): raise ValueError('anchor request body hash mismatch '+rid)
            request_evidence.append({'request_id':rid,'method':method,'params':params,'params_sha256':row['params_sha256'],'request_body_sha256':row['request_body_sha256'],'request_body_provenance':'reconstructed-and-hash-proven','source_sha256_at_dispatch':row.get('source_sha256')})
        else: raise ValueError('unsupported ledger method '+str(method))
        rp=(Path(out)/row['raw_path']).resolve()
        if Path(out).resolve() not in rp.parents: raise ValueError('raw pointer escapes source directory')
        body=rp.read_bytes()
        if len(body)!=int(row.get('response_bytes',-1)) or sha(body)!=row.get('raw_sha256'): raise ValueError('raw response tamper '+rid)
        obj=json.loads(body)
        if obj.get('id')!=rid or 'result' not in obj: raise ValueError('wrong response id or missing result '+rid)
        if method=='eth_chainId':
            if obj['result']!='0x1237': raise ValueError('chain anchor mismatch '+rid)
            anchor_results['chainId']=obj['result']; continue
        if method=='eth_getBlockByNumber':
            head=man['head']
            if not obj['result'] or obj['result'].get('hash','').lower()!=head['hash'].lower() or int(obj['result'].get('timestamp','0x0'),16)!=head['timestamp']: raise ValueError('frozen head anchor mismatch '+rid)
            anchor_results['head']=obj['result']['hash'].lower(); continue
        if not isinstance(obj['result'],list): raise ValueError('getLogs result is not an array '+rid)
        valid_requests.append((rid,row,lo,hi,obj['result']))
    # Validate every record before trusting its range. Invalid schemas and conflicts leave ranges pending.
    for rid,row,lo,hi,rawlogs in valid_requests:
        local=[]; invalid=False
        for raw in rawlogs:
            e=valid_log(raw,lo,hi)
            if not e: rejected_log_count+=1; invalid=True; continue
            key=(e['blockHash'],e['transactionHash'],e['logIndex'])
            item={'event':e,'request_id':rid,'raw_path':row['raw_path'],'body_sha256':sha(canon(e)),'raw_item_sha256':sha(canon(raw)),'params_sha256':row['params_sha256'],'request_body_sha256':row['request_body_sha256'],'raw_sha256':row['raw_sha256']}
            identity_request_ids.setdefault(key,set()).add(rid)
            if key in events and events[key]['event']!=e:
                conflicts.add(key); conflict_ids.update(identity_request_ids[key]); events.pop(key,None)
            elif key in events: duplicate_count+=1
            elif key not in conflicts: events[key]=item
            local.append(key)
        row['_schema_valid']=not invalid
    groups={}
    for v in events.values():
        e=v['event']; groups.setdefault((e['blockHash'],e['blockNumber'],e['transactionHash']),[]).append(v)
    candidates=[]
    for key,items in sorted(groups.items()):
        if len(items)>=2:
            items=sorted(items,key=lambda a:a['event']['logIndex'])
            candidates.append({'blockHash':key[0],'blockNumber':key[1],'transactionHash':key[2],'swap_count':len(items),'event_keys':[[v['event']['blockHash'],v['event']['transactionHash'],v['event']['logIndex']] for v in items],'body_sha256':sha(canon(items)),'raw_pointers':[{'request_id':v['request_id'],'raw_path':v['raw_path'],'params_sha256':v['params_sha256'],'request_body_sha256':v['request_body_sha256'],'raw_sha256':v['raw_sha256'],'raw_item_sha256':v['raw_item_sha256']} for v in items],'closed_arbitrage':False})
    assignments=[]
    for rid,row,lo,hi,rawlogs in valid_requests:
        if row.get('_schema_valid') and rid not in conflict_ids:
            assignments.extend({'window':w,'from_block':lo,'to_block':hi,'request_id':rid} for w in row['window'].split('|'))
    by={}
    for a in assignments: by.setdefault(a['window'],[]).append((a['from_block'],a['to_block']))
    coverage=[]
    for w,spans in sorted(by.items()):
        spans.sort(); merged=[]
        for lo,hi in spans:
            if merged and lo<=merged[-1][1]+1: merged[-1]=(merged[-1][0],max(hi,merged[-1][1]))
            else: merged.append((lo,hi))
        coverage.append({'window':w,'covered_intervals':[list(x) for x in merged]})
    requested=[{'window':f'p3_seg{i+1}','from_block':a,'to_block':b} for i,(a,b) in enumerate(man['input_basis']['segments'])]
    h=man['head']['safehead_recent_7d']; requested.append({'window':'recent_7d','from_block':h['requested_from'],'to_block':h['requested_to']})
    covered={x['window']:x['covered_intervals'] for x in coverage}; pending=[]
    for req in requested:
        cur=req['from_block']
        for a,b in covered.get(req['window'],[]):
            if cur<a: pending.append({'window':req['window'],'from_block':cur,'to_block':a-1})
            cur=max(cur,b+1)
        if cur<=req['to_block']: pending.append({'window':req['window'],'from_block':cur,'to_block':req['to_block']})
    topic_counts={k:sum(v['event']['topic_class']==k for v in events.values()) for k in ('v2','v3_family','pancake_v3_type','v4_type')}
    queried_topics=sorted({t for _,row,_,_,_ in valid_requests for t in (QUERY_TOPICS if row.get('params') is not None else LEGACY_QUERY_TOPICS)})
    missing_topics={}
    if TOPICS['pancake_v3_type'] not in queried_topics: missing_topics['pancake_v3_type']=TOPICS['pancake_v3_type']
    missing_topics['slipstream_type']='UNVERIFIED_TOPIC'
    topic_coverage={'queried_topics':queried_topics,'missing_topics':missing_topics,'coverage_scope':'ONLY_COLLECTED_3_TOPICS' if TOPICS['pancake_v3_type'] not in queried_topics else 'FOUR_VERIFIED_SIGNATURE_TOPICS; SLIPSTREAM_UNVERIFIED'}
    result={'source_evidence_root':str(Path(out).resolve()),'requested_intervals':requested,'events':list(events.values()),'candidates':candidates,'coverage':coverage,'pending_intervals':pending,'requests':request_evidence,'duplicate_identical_count':duplicate_count,'conflict_count':len(conflicts),'topic_coverage':topic_coverage,'economic_fields':{'protocol_identity':'UNKNOWN','usd_volume':'UNKNOWN','net_profit':'UNKNOWN','capture':'UNKNOWN'}}
    dest.mkdir(parents=True,exist_ok=True)
    ledger_files=sorted((Path(out)/'ledger').glob('*.jsonl'))
    (dest/'actual_request_ledger.jsonl').write_bytes(b''.join(p.read_bytes() for p in ledger_files))
    (dest/'canonical_events.json').write_bytes(canon(result['events'])+b'\n'); (dest/'candidate_index.json').write_bytes(canon(candidates)+b'\n'); (dest/'replay.json').write_bytes(canon(result)+b'\n')
    charged_req,charged_bytes=budget_totals(); getlogs=[r for r in completed.values() if r.get('method')=='eth_getLogs']; successful=[r for r in getlogs if r.get('status')==200]
    if Path(out).resolve()==LEGACY_OUT.resolve():
        budget_rows=readrows(BUDGET); reserve_ids={r['request_id']:int(r.get('reserve_bytes',r.get('reserved_bytes',0))) for r in budget_rows if r.get('type')=='reserve'}
        budget_done={r['request_id']:r for r in budget_rows if r.get('type')=='complete'}
        for rid,row in completed.items():
            if rid not in reserve_ids or rid not in budget_done: raise ValueError('shared budget/ledger request mismatch '+rid)
            if int(budget_done[rid].get('actual_bytes',-1))!=int(row.get('response_bytes',-2)): raise ValueError('shared budget actual byte mismatch '+rid)
    dispatch_without_complete=sorted(set(dispatched)-set(completed))
    manifest={'status':'PARTIAL','frozen_source_manifest_sha256':EXPECTED_MANIFEST,'source_sha256_at_dispatch':sorted({r.get('source_sha256') for r in completed.values() if r.get('source_sha256')}),'chain_id':4663,'verified_chain_id':anchor_results.get('chainId'),'frozen_head_number':man['head']['number'],'frozen_head_hash':man['head']['hash'],'verified_head_hash':anchor_results.get('head'),'endpoint':ENDPOINT,'actual_http_200_count':sum(r.get('status')==200 for r in completed.values()),'actual_getlogs_200_count':len(successful),'actual_getlogs_bytes':sum(int(r.get('response_bytes',0)) for r in successful),'actual_all_response_bytes':sum(int(r.get('response_bytes',0)) for r in completed.values()),'shared_budget_requests_including_baseline':charged_req,'shared_budget_bytes_charged_including_baseline':charged_bytes,'baseline_requests':BASELINE_REQUESTS,'baseline_bytes':BASELINE_BYTES,'coverage':coverage,'pending_intervals':pending,'topic_coverage':topic_coverage,'counts':{'canonical_events':len(events),'duplicate_identical':duplicate_count,'conflicts_excluded':len(conflicts),'multi_swap_candidates':len(candidates)},'schema_errors':{'rejected_log_records':rejected_log_count,'conflicting_identity_records':len(conflicts),'http_non_200':sum(r.get('status')!=200 for r in completed.values()),'dispatch_without_complete_ids':dispatch_without_complete,'incomplete_ranges_due_schema_or_conflict':len([x for x in valid_requests if not x[1].get('_schema_valid') or x[0] in conflict_ids])},'economic_fields':result['economic_fields']}
    (dest/'census_manifest.json').write_bytes(canon(manifest)+b'\n')
    return result
def intervals(man):
    p=[(int(x[0]),int(x[1]),f'p3_seg{i+1}') for i,x in enumerate(man['input_basis']['segments'])]
    h=man['head']['safehead_recent_7d']; recent=(h['requested_from'],h['requested_to'],'recent_7d')
    spans=[]
    # Fair first pass: one bounded chunk from every requested P3 segment.
    for a,b,n in p: spans.append((a,min(b,a+4999),[n,'recent_7d']))
    # Complete the rest of each P3 segment chronologically.
    for a,b,n in p:
        cur=a+5000
        while cur<=b: spans.append((cur,min(b,cur+4999),[n,'recent_7d'])); cur+=5000
    # Then cover only recent-window blocks not already queried by P3.
    cur=recent[0]
    for a,b,_ in sorted(p):
        if b<cur or a>recent[1]: continue
        if cur<a:
            q=cur
            while q<a: spans.append((q,min(a-1,q+4999),['recent_7d'])); q+=5000
        cur=max(cur,b+1)
    while cur<=recent[1]: spans.append((cur,min(recent[1],cur+4999),['recent_7d'])); cur+=5000
    return spans
def request(method,params,rid,timeout=30):
    if method not in ('eth_chainId','eth_getBlockByNumber','eth_getLogs'): raise ValueError('method outside read-only allowlist')
    if method=='eth_getLogs':
        filt=params[0]; lo=int(filt['fromBlock'],16); hi=int(filt['toBlock'],16)
        if hi<lo or hi-lo+1>5000: raise ValueError('getLogs range guard rejected before RPC')
    payload=canon({'jsonrpc':'2.0','id':rid,'method':method,'params':params})
    req=urllib.request.Request(ENDPOINT,data=payload,headers={'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(req,timeout=timeout) as r:
            if r.status==429: raise RuntimeError('HTTP 429 durable stop')
            data=r.read(MAX_BODY+1); status=r.status
    except urllib.error.HTTPError as e:
        if e.code==429: raise RuntimeError('HTTP 429 durable stop')
        data=e.read(MAX_BODY+1); status=e.code
    return payload,status,data
def run(out=OUT):
    if sha(MANIFEST.read_bytes())!=EXPECTED_MANIFEST: raise RuntimeError('frozen manifest SHA mismatch')
    man=json.loads(MANIFEST.read_text()); out.mkdir(parents=True,exist_ok=True); (out/'ledger').mkdir(exist_ok=True); (out/'raw').mkdir(exist_ok=True); init_budget()
    tasklock=LOCK.open('a+'); fcntl.flock(tasklock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    ledger=out/'ledger'/'requests.jsonl'
    if (DATA/'range-budget'/'STOP_429').exists(): raise RuntimeError('shared durable 429 stop marker present')
    if datetime.now(timezone.utc).timestamp()>=datetime.fromisoformat(DEADLINE_UTC).timestamp(): return offline_replay(out)
    completed={(tuple(r.get('span') or ()),r.get('window')) for r in readrows(ledger) if r.get('state')=='complete' and r.get('method')=='eth_getLogs'}
    # Chain identity and frozen head anchors are verified before census dispatch.
    for method,params in [('eth_chainId',[]),('eth_getBlockByNumber',[hex(man['head']['number']),False])]:
        if time.time()+30>=datetime.fromisoformat(DEADLINE_UTC).timestamp(): return offline_replay(out)
        rid=uuid.uuid4().hex
        if not reserve_budget(rid,out): return offline_replay(out)
        payload,status,body=request(method,params,rid); raw=out/'raw'/(rid+'.body'); raw.write_bytes(body)
        append(ledger,{'request_id':rid,'state':'complete','method':method,'params':params,'span':None,'params_sha256':sha(canon(params)),'request_body_sha256':sha(payload),'raw_path':str(raw.relative_to(out)),'raw_sha256':sha(body),'response_bytes':len(body),'status':status,'source_sha256':sha(Path(__file__).read_bytes()),'utc':utc()})
        append(BUDGET,{'type':'complete','request_id':rid,'actual_bytes':len(body),'reserved_bytes':MAX_BODY,'status':status,'utc':utc()})
        obj=json.loads(body)
        if obj.get('id')!=rid: raise RuntimeError('wrong response id')
        val=obj.get('result')
        if method=='eth_chainId' and val!='0x1237': raise RuntimeError('chain ID mismatch')
        if method=='eth_getBlockByNumber' and (not val or val.get('hash','').lower()!=man['head']['hash'].lower() or int(val.get('timestamp','0x0'),16)!=man['head']['timestamp']): raise RuntimeError('frozen head anchor mismatch')
    # Use unique immutable IDs; each pre-dispatch reservation is globally fsynced.
    for lo,hi,names in intervals(man):
        if time.time()+30>=datetime.fromisoformat(DEADLINE_UTC).timestamp(): break
        window='|'.join(names)
        if ((lo,hi),window) in completed: continue
        rid=uuid.uuid4().hex
        if not reserve_budget(rid,out): return offline_replay(out)
        method='eth_getLogs'; params=[{'fromBlock':hex(lo),'toBlock':hex(hi),'topics':[QUERY_TOPICS]}]
        params_sha=sha(canon(params)); srcsha=sha(Path(__file__).read_bytes())
        pre={'request_id':rid,'state':'dispatched','method':method,'window':window,'span':[lo,hi],'params':params,'params_sha256':params_sha,'request_body_sha256':sha(canon({'jsonrpc':'2.0','id':rid,'method':method,'params':params})),'source_sha256':srcsha,'utc':utc()}; append(ledger,pre)
        try: payload,status,body=request(method,params,rid)
        except RuntimeError as e:
            if '429' in str(e):
                append(DATA/'range-budget'/'STOP_429',{'request_id':rid,'utc':utc(),'reason':str(e)})
                append(out/'stop.jsonl',{'reason':'HTTP 429','request_id':rid})
            raise
        rawpath=out/'raw'/(rid+'.body'); rawpath.write_bytes(body)
        row={**pre,'state':'complete','status':status,'raw_path':str(rawpath.relative_to(out)),'raw_sha256':sha(body),'response_bytes':len(body),'request_body_sha256':sha(payload)}; append(ledger,row)
        append(BUDGET,{'type':'complete','request_id':rid,'actual_bytes':len(body),'reserved_bytes':MAX_BODY,'status':status,'utc':utc()})
        if len(body)>MAX_BODY:
            append(out/'stop.jsonl',{'reason':'response truncated over 64MiB; unverifiable','request_id':rid}); return offline_replay(out)
        obj=json.loads(body)
        if obj.get('id')!=rid: append(out/'stop.jsonl',{'reason':'wrong response id','request_id':rid}); return offline_replay(out)
        offline_replay(out)
        completed.add(((lo,hi),window))
    return offline_replay(out)
def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--replay',action='store_true'); ap.add_argument('--out',type=Path); a=ap.parse_args()
    if a.replay: result=offline_replay(a.out or LEGACY_OUT,OUT)
    else: result=run(a.out or OUT)
    print(json.dumps({'events':len(result['events']),'candidates':len(result['candidates']),'conflicts':result['conflict_count'],'coverage':result['coverage']},sort_keys=True))
if __name__=='__main__': main()
