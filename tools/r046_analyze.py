#!/usr/bin/env python3
"""Offline, identity-strict R046 analysis. Synthetic inputs are never real evidence."""
import argparse, csv, hashlib, json, math
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

TRANSFER='0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef'
V2='0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822'
V3='0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67'
V4='0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f'
DEPOSIT='0xe1fffcc4923d04b559f4d29a8bfc6cda04eb5b0d3c460751c2402c5c5cc9109c'
WITHDRAW='0x7fcf532c15f0a6db0bd6d0e038bea71d30d808c7d98cb3bf7268a95bf5081b65'
# Primary signatures are documented in config/topics.toml [liquidity] and
# checked in rust/tests/audit10_regressions.rs. Collect remains unknown/fail-closed.
V3_MINT='0x7a53080ba414158be7ec69b987b5fb7d07dee101fe85488f0853ae16239d0bde'
V3_BURN='0x0c396cd989a39f4459b5fa1aed6a9a8dcdbc45908acfd67e028cd568da98982c'
V4_MODIFY='0xf208f4912782fd25c7f114ca3723a2d5dd6f3bcc3ac8db5af63baa85f711d5ec'
LIQUIDITY_TOPICS={V3_MINT,V3_BURN,V4_MODIFY}
ZERO='0x'+'0'*40

def hx(v):
    if isinstance(v,int): return v
    if not isinstance(v,str) or not v: raise ValueError('missing integer')
    return int(v,16) if v.startswith('0x') else int(v)
def signed(word,bits=256):
    n=int(word,16); low=n&((1<<bits)-1); negative=bool(low&(1<<(bits-1)))
    upper=n>>bits
    if upper != (((1<<(256-bits))-1) if negative and bits<256 else 0):raise ValueError('noncanonical signed ABI padding')
    return low-(1<<bits) if negative else low
def addr(v):
    if not isinstance(v,str) or len(v)!=42 or not v.startswith('0x'): raise ValueError('bad address')
    int(v[2:],16); return v.lower()
def topic_addr(v):
    if not isinstance(v,str) or len(v)!=66 or not v.startswith('0x') or v[2:26]!='0'*24: raise ValueError('bad indexed address padding')
    return '0x'+v[-40:].lower()
def words(data,n):
    if not isinstance(data,str) or len(data)!=2+64*n or not data.startswith('0x'): raise ValueError('bad ABI data length')
    return [data[2+i*64:2+(i+1)*64] for i in range(n)]
def q(xs,p):
    if not xs:return None
    z=sorted(xs); x=(len(z)-1)*p; i=math.floor(x); j=math.ceil(x); return z[i]+(z[j]-z[i])*(x-i)
def unit_usd(d,asset,bh):
    try:
        p=d.get('prices',{})[asset];evidence=p.get('evidence',{});digest=hashlib.sha256(json.dumps(evidence,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        if str(p.get('block_hash','')).lower()!=bh or not p.get('source') or p.get('proof_sha256')!=digest or evidence.get('block_hash')!=bh or evidence.get('asset')!=asset:raise ValueError()
        decimals=d.get('token_decimals',{}).get(asset)
        if decimals is None:raise ValueError()
        usd=Decimal(str(p['usd']));decimals=int(decimals)
        if not usd.is_finite() or decimals<0:raise ValueError()
        return usd,decimals
    except (ValueError,KeyError,InvalidOperation,TypeError):return None
def load(path):
    d=json.loads(Path(path).read_text()); base=Path(path).resolve().parent
    for field in ('receipts','traces','transactions'):
        expanded=[]
        for x in d.get(field,[]):
            if '$fixture' not in x: expanded.append(x); continue
            data=json.loads((base/x['$fixture']).read_text())
            if field=='traces':
                found=[t for t in data if str(t.get('txHash','')).lower()==str(x.get('txHash','')).lower()]
                if len(found)!=1: raise ValueError('trace reference ambiguous')
                expanded.append(found[0])
            else: expanded.extend(data if isinstance(data,list) else [data])
        d[field]=expanded
    return adapt_input(d)
def adapt_collector_capture(run_path,context_path):
    """Join bounded collector responses by request id and canonical full-block tx membership."""
    run_path=Path(run_path);context=json.loads(Path(context_path).read_text());run=json.loads(run_path.read_text())
    if run.get('status')!='READS_COMPLETE' or run.get('preflight',{}).get('chain_id')!=4663:raise ValueError('capture is not a completed chain-4663 read')
    ledger=[]
    for line in (run_path.parent/'ledger.jsonl').read_text().splitlines():
        if line.strip():ledger.append(json.loads(line))
    req_by_id={}
    for item in ledger:
        if item.get('phase')!='window_collection':continue
        for req in item.get('requests',[]):
            rid=str(req.get('id'))
            if rid in req_by_id:raise ValueError('duplicate request id in collector ledger')
            req_by_id[rid]=req
    response_list=[x for x in run.get('results',[]) if isinstance(x,dict)];resp_by_id={str(x.get('id')):x for x in response_list}
    if len(resp_by_id)!=len(response_list) or set(req_by_id)!=set(resp_by_id) or any('error' in x or x.get('jsonrpc')!='2.0' for x in resp_by_id.values()):raise ValueError('capture request/response identity is incomplete')
    raw_response_by_id={}
    for line in (run_path.parent/'raw_http.jsonl').read_text().splitlines():
        if not line.strip():continue
        item=json.loads(line)
        if item.get('phase')!='window_collection':continue
        raw=bytes.fromhex(item.get('response_raw_hex',''))
        if item.get('response_truncated') or item.get('transport_error') or hashlib.sha256(raw).hexdigest()!=item.get('response_sha256'):raise ValueError('raw bounded HTTP evidence is truncated or SHA-mismatched')
        payload=json.loads(raw);payload=payload if isinstance(payload,list) else [payload]
        for response in payload:
            rid=str(response.get('id'))
            if rid in raw_response_by_id:raise ValueError('duplicate raw HTTP response id')
            raw_response_by_id[rid]=response
    if raw_response_by_id!=resp_by_id:raise ValueError('parsed collector results differ from preserved raw HTTP bodies')
    blocks_by_number={};receipts_by_number={};traces_by_number={};issues=[];block_conflicts=set();receipt_conflicts=set();trace_conflicts=set()
    for rid,req in req_by_id.items():
        method=req.get('method');params=req.get('params',[]);result=resp_by_id[rid].get('result')
        if method=='eth_getBlockByNumber':
            if len(params)!=2 or params[0] in ('latest','pending','safe','finalized') or not isinstance(result,dict) or not result.get('hash') or not isinstance(result.get('transactions'),list):continue
            key=str(params[0]).lower()
            if key in blocks_by_number and blocks_by_number[key]!=result:issues.append('CONFLICTING_BLOCK_RESPONSE:'+key);block_conflicts.add(key)
            else:blocks_by_number[key]=result
        elif method=='eth_getBlockReceipts':
            if params and isinstance(result,list):
                key=str(params[0]).lower()
                if key in receipts_by_number and receipts_by_number[key]!=result:issues.append('CONFLICTING_RECEIPTS_RESPONSE:'+key);receipt_conflicts.add(key)
                else:receipts_by_number[key]=result
        elif method=='debug_traceBlockByNumber':
            if len(params)==2 and params[0] not in ('latest','pending','safe','finalized') and params[1].get('tracer')=='callTracer' and isinstance(result,list):
                key=str(params[0]).lower()
                if key in traces_by_number and traces_by_number[key]!=result:issues.append('CONFLICTING_TRACE_RESPONSE:'+key);trace_conflicts.add(key)
                else:traces_by_number[key]=result
    blocks=[];transactions=[];receipts=[];traces=[]
    for number,block in blocks_by_number.items():
        bh=str(block['hash']).lower();bn=hx(block['number']);blocks.append({'hash':bh,'number':hex(bn),'parentHash':str(block.get('parentHash','')).lower()})
        full={};block_ok=number not in block_conflicts and number not in receipt_conflicts and number not in trace_conflicts
        for tx in block['transactions']:
            if not isinstance(tx,dict) or not all(tx.get(f) is not None for f in ('hash','from','to','value','transactionIndex')):block_ok=False;continue
            th=str(tx['hash']).lower()
            if th in full or str(tx.get('blockHash','')).lower()!=bh or hx(tx.get('blockNumber'))!=bn:block_ok=False;continue
            full[th]=tx;transactions.append(tx)
        rr=[] if number in receipt_conflicts else receipts_by_number.get(number,[]);receipt_hashes=[]
        for receipt in rr:
            th=str(receipt.get('transactionHash','')).lower()
            if str(receipt.get('blockHash','')).lower()!=bh or th not in full or hx(receipt.get('blockNumber'))!=bn:block_ok=False;continue
            receipt_hashes.append(th);receipts.append(receipt)
        raw_traces=[] if number in trace_conflicts else traces_by_number.get(number,[]);trace_map={}
        for item in raw_traces:
            th=str(item.get('txHash','')).lower()
            if not th or th in trace_map or th not in full or not isinstance(item.get('result'),dict):block_ok=False;continue
            trace_map[th]=item
        complete=block_ok and set(receipt_hashes)==set(full) and len(receipt_hashes)==len(set(receipt_hashes)) and set(trace_map)==set(full)
        if not complete:issues.append('BLOCK_JOIN_INCOMPLETE:'+number)
        for th,item in trace_map.items():
            # blockHash is assigned only after exact request block + full transaction hash membership + receipt join.
            if th not in full or th not in receipt_hashes:continue
            traces.append({'blockHash':bh,'txHash':th,'tracer':'callTracer','complete':complete,'result':item['result'],'join_proof':{'request_block':number,'canonical_fulltx_hash':th,'receipt_hash':th}})
    d={k:v for k,v in context.items() if k not in ('blocks','transactions','receipts','traces')}
    d.update({'blocks':blocks,'transactions':transactions,'receipts':receipts,'traces':traces,'rpc_collection_manifest':run.get('run_manifest'),'collector_adapter_issues':issues})
    return adapt_input(d)
def adapt_input(d):
    """Normalize the R046A recorder names without inventing clocks or frame evidence."""
    feeds=[]
    for original in d.get('feed',[]):
        f=dict(original)
        aliases={'recv_monotonic_ns':'mono_ns','recv_wall_ns':'wall_ns','tx_hash':'hash'}
        for src,dst in aliases.items():
            if dst not in f and src in f:f[dst]=f[src]
        feeds.append(f)
    d['feed']=feeds
    manifest=d.get('run_manifest')
    if feeds and (not isinstance(manifest,dict) or not manifest.get('run_id') or not manifest.get('machine_id')):
        d['run_manifest_status']='UNKNOWN'
    else:d['run_manifest_status']='PRESENT' if manifest else 'UNKNOWN'
    return d
def _proof_ok(pool):
    proof=pool.get('binding_proof') or {}
    evidence=proof.get('evidence')
    if not isinstance(evidence,dict):return False
    digest=hashlib.sha256(json.dumps(evidence,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    if proof.get('sha256')!=digest or pool.get('proof_sha256')!=digest or not proof.get('source') or not proof.get('block_hash') or proof.get('verified') is not True:return False
    expected={'token0':pool.get('token0'),'token1':pool.get('token1')}
    for field in ('address','manager','poolId','hook'):
        if field in pool:expected[field]=pool.get(field)
    receipt_id=evidence.get('receipt_identity')
    return (all(str(evidence.get(k,'')).lower()==str(v).lower() for k,v in expected.items()) and evidence.get('chain_id')==4663 and
            evidence.get('block_hash')==proof.get('block_hash') and isinstance(receipt_id,list) and len(receipt_id)==2 and receipt_id[0]==proof.get('block_hash') and
            all(isinstance(x,str) and x.startswith('0x') and len(x)==66 for x in receipt_id))
def pool_map(d):
    out={}; unknown=[]; conflicted=set()
    def bind(key,value):
        if key in conflicted:return
        if key in out and out[key]!=value:
            out.pop(key,None);conflicted.add(key);unknown.append({'pool':str(key),'reason':'CONFLICTING_POOL_BINDING'})
        else:out[key]=value
    for p in d.get('pools',[]):
        kind=str(p.get('kind','')).lower()
        if kind in ('v2','v3','v2_v3'):
            try:
                a=addr(p['address']); t0=addr(p['token0']);t1=addr(p['token1'])
                if t0==t1 or not _proof_ok(p): raise ValueError()
                bind((kind,a),(t0,t1,p))
                # v2_v3 is not sufficient ABI identity: require an explicit family.
                if kind=='v2_v3': out.pop((kind,a),None); unknown.append({'pool':a,'reason':'FAMILY_UNKNOWN'})
            except Exception: unknown.append({'pool':p.get('address') or p.get('manager'),'reason':'POOL_BINDING_UNKNOWN'})
        elif kind=='v4':
            try:
                m=addr(p['manager']); pid=str(p['poolId']).lower(); hook=addr(p['hook'])
                t0=addr(p['token0']);t1=addr(p['token1'])
                if len(pid)!=66 or not pid.startswith('0x') or t0==t1 or not _proof_ok(p): raise ValueError()
                if p.get('hook_status') not in ('hooked','no_hook'): raise ValueError()
                bind(('v4',m,pid,hook),(t0,t1,p))
            except Exception: unknown.append({'pool':p.get('manager'),'reason':'V4_BINDING_OR_HOOK_UNKNOWN'})
    return out,unknown
def _event_identity(l,r):
    if (str(l.get('blockHash','')).lower()!=str(r.get('blockHash','')).lower() or
        str(l.get('transactionHash','')).lower()!=str(r.get('transactionHash','')).lower() or
        hx(l.get('blockNumber'))!=hx(r.get('blockNumber')) or
        hx(l.get('transactionIndex'))!=hx(r.get('transactionIndex')) or l.get('removed') is not False): raise ValueError('log/receipt identity mismatch or removed')
    hx(l.get('logIndex'))
def _swap(l,pmap):
    topics=l.get('topics',[]); sig=str(topics[0]).lower() if topics else ''
    a=str(l.get('address','')).lower()
    for (kind,paddr,*rest),(t0,t1,p) in pmap.items():
        if kind in ('v2','v3') and paddr==a:
            if kind=='v2' and sig==V2:
                if len(topics)!=3: raise ValueError('v2 topics length')
                w=words(l.get('data'),4); ain0,ain1,aout0,aout1=[int(x,16) for x in w]
                if (ain0>0 and aout1>0 and ain1==aout0==0): return dict(kind='v2',pool=a,token_in=t0,token_out=t1,amount_in=ain0,amount_out=aout1)
                if (ain1>0 and aout0>0 and ain0==aout1==0): return dict(kind='v2',pool=a,token_in=t1,token_out=t0,amount_in=ain1,amount_out=aout0)
                raise ValueError('v2 swap amounts do not identify one direction')
            if kind=='v3' and sig==V3:
                if len(topics)!=3: raise ValueError('v3 topics length')
                w=words(l.get('data'),5); a0=signed(w[0]);a1=signed(w[1])
                if a0>0 and a1<0:return dict(kind='v3',pool=a,token_in=t0,token_out=t1,amount_in=a0,amount_out=-a1)
                if a1>0 and a0<0:return dict(kind='v3',pool=a,token_in=t1,token_out=t0,amount_in=a1,amount_out=-a0)
                raise ValueError('v3 signed deltas do not identify one direction')
    if sig==V4:
        if len(topics)!=3: raise ValueError('v4 topics length')
        pid=str(topics[1]).lower()
        # v4 event amount0/amount1 are int128; manager + poolId + hook must match unique proof.
        found=[]
        for key,(t0,t1,p) in pmap.items():
            if len(key)==4:
                kind,m,pid0,hook=key
                if kind=='v4' and m==a and pid0==pid: found.append((pid0,hook,t0,t1,p))
        if len(found)!=1: raise ValueError('v4 manager/poolId/hook binding unknown or ambiguous')
        _,hook,t0,t1,p=found[0]; w=words(l.get('data'),6);a0=signed(w[0],128);a1=signed(w[1],128)
        if a0>0 and a1<0:return dict(kind='v4',pool=a+'|'+pid+'|'+hook,token_in=t0,token_out=t1,amount_in=a0,amount_out=-a1)
        if a1>0 and a0<0:return dict(kind='v4',pool=a+'|'+pid+'|'+hook,token_in=t1,token_out=t0,amount_in=a1,amount_out=-a0)
        raise ValueError('v4 signed deltas do not identify one direction')
    return None
def analyze(d):
    issues=list(d.get('collector_adapter_issues',[])); pmap,punknown=pool_map(d); issues += [x['reason'] for x in punknown]
    receipts={}; traces={}; txs={}; conflicted=set()
    for field,target,keyfields in [('receipts',receipts,('blockHash','transactionHash')),('traces',traces,('blockHash','txHash')),('transactions',txs,('blockHash','hash'))]:
        payloads=defaultdict(set)
        for x in d.get(field,[]):
            try:k=tuple(str(x[z]).lower() for z in keyfields); assert all(k)
            except Exception: issues.append('MISSING_'+field.upper()+'_IDENTITY');continue
            payloads[k].add(json.dumps(x,sort_keys=True,separators=(',',':')))
        for k,vals in payloads.items():
            if len(vals)>1:conflicted.add(k);issues.append('CONFLICTING_'+field.upper()+'_PAYLOAD')
            elif k not in target:target[k]=json.loads(next(iter(vals)))
    # Feed supports a per-sequence heartbeat/manifest and multiple ordinal txs per sequence.
    feed=d.get('feed',[]); manifests=d.get('frame_manifest',[]); groups=defaultdict(list); bad_edges=defaultdict(list); badseqs=defaultdict(set); arrivals=defaultdict(list)
    for f in feed:
        req=('run_id','machine_id','seq','ordinal','mono_ns','hash')
        if any(f.get(z) is None for z in req):issues.append('FEED_IDENTITY_MISSING');continue
        groups[(f['run_id'],f['machine_id'])].append(f);arrivals[(f['run_id'],f['machine_id'],str(f['hash']).lower())].append(f)
    if any(len(fs)>1 for fs in arrivals.values()):issues.append('DUPLICATE_FEED_TX_HASH')
    run_manifest=d.get('run_manifest') if isinstance(d.get('run_manifest'),dict) else {}
    for key,fs in groups.items():
        fs.sort(key=lambda x:(int(x['seq']),int(x['ordinal']))); seqs=defaultdict(list)
        for f in fs:seqs[int(f['seq'])].append(f)
        if run_manifest and (run_manifest.get('run_id'),run_manifest.get('machine_id'))!=key:
            issues.append('FEED_RUN_MANIFEST_MISMATCH');badseqs[key].update(seqs)
        for f in fs:
            seq=int(f['seq'])
            for field,low,high in (('mono_ns','mono_start_ns','mono_end_ns'),('wall_ns','wall_start_ns','wall_end_ns')):
                if f.get(field) is None:continue
                value=int(f[field])
                if (run_manifest.get(low) is not None and value<int(run_manifest[low])) or (run_manifest.get(high) is not None and value>int(run_manifest[high])):
                    issues.append('FEED_TIMESTAMP_OUTSIDE_RUN');badseqs[key].add(seq)
        mm=[m for m in manifests if (m.get('run_id'),m.get('machine_id'))==key]
        if mm:
            expected=set()
            for m in mm:
                expected.update(range(int(m['seq_start']),int(m['seq_end'])+1))
                expected.update(int(z) for z in m.get('empty_seqs',[]))
            empty={int(z) for m in mm for z in m.get('empty_seqs',[])}
            missing=expected-set(seqs)-empty
            if missing:
                issues.append('FEED_FRAME_GAP')
                observed=sorted(seqs)
                for left,right in zip(observed,observed[1:]):
                    if any(left < m <= right for m in missing):bad_edges[key].append((left,right))
        elif len(fs): issues.append('FEED_COVERAGE_UNKNOWN')
        ordered=sorted(fs,key=lambda x:(int(x['seq']),int(x['ordinal'])))
        for seq,items in seqs.items():
            ordinals=[int(x['ordinal']) for x in items]
            if len(ordinals)!=len(set(ordinals)) or any(b<=a for a,b in zip(ordinals,ordinals[1:])):issues.append('FEED_ORDINAL_CONFLICT');badseqs[key].add(seq)
        for a,b in zip(ordered,ordered[1:]):
            if int(b['mono_ns'])<int(a['mono_ns']):issues.append('FEED_MONO_CONFLICT');bad_edges[key].append((int(a['seq']),int(b['seq'])))
            if int(b['seq'])==int(a['seq']) and int(b['mono_ns'])!=int(a['mono_ns']):issues.append('FEED_MONO_CONFLICT');badseqs[key].add(int(a['seq']))
        observed=sorted(seqs)
        if not mm:
            for left,right in zip(observed,observed[1:]):
                if right>left+1:issues.append('FEED_SEQUENCE_GAP');bad_edges[key].append((left,right))
    def feed_edge_valid(fa,fb):
        ka=(fa.get('run_id'),fa.get('machine_id'));kb=(fb.get('run_id'),fb.get('machine_id'))
        if ka!=kb:return False
        lo,hi=sorted((int(fa['seq']),int(fb['seq'])))
        if lo in badseqs[ka] or hi in badseqs[ka]:return False
        return not any(lo<=a and b<=hi for a,b in bad_edges[ka])
    block_payloads=defaultdict(set)
    for block in d.get('blocks',[]):
        if block.get('hash'):block_payloads[str(block['hash']).lower()].add(json.dumps(block,sort_keys=True,separators=(',',':')))
    blocks={key:json.loads(next(iter(vals))) for key,vals in block_payloads.items() if len(vals)==1}
    if any(len(vals)>1 for vals in block_payloads.values()):issues.append('CONFLICTING_BLOCK_PAYLOAD')
    rows=[]; receipt_rows=[]
    executors={addr(a) for a in d.get('executor_addresses',[])}
    proof=d.get('executor_proof',{})
    for k,r in receipts.items():
        bh,th=k; t=traces.get(k); tx=txs.get(k); invalid=k in conflicted or (bh,th) in conflicted; reasons=[]; gains=defaultdict(int); swaps=[]; pooltouch=set()
        if not t or not tx:invalid=True; reasons.append('RECEIPT_TRACE_TX_JOIN_MISSING')
        if tx:
            if str(tx.get('blockHash','')).lower()!=bh or str(tx.get('hash','')).lower()!=th:invalid=True;reasons.append('TX_IDENTITY_MISMATCH')
        native_gross=[]
        if t:
            root=t.get('result',t)
            if t.get('tracer')!='callTracer' or t.get('complete') is not True:invalid=True;reasons.append('TRACE_NOT_CANONICAL_COMPLETE_CALLTRACER')
            if root.get('error') or (root.get('status') is not None and hx(root.get('status'))==0):invalid=True;reasons.append('TRACE_ROOT_REVERT_CONFLICT')
            for fld in ('from','to','value'):
                if fld not in root or fld not in (tx or {}):invalid=True;reasons.append('TRACE_ROOT_FIELD_MISSING');break
                if fld=='value':match=hx(root[fld])==hx(tx[fld])
                else:match=str(root[fld]).lower()==str(tx[fld]).lower()
                if not match:invalid=True;reasons.append('TRACE_ROOT_TX_MISMATCH')
        if r.get('status') is None or hx(r['status'])!=1: invalid=True;reasons.append('RECEIPT_NOT_SUCCESS')
        if tx and r.get('from') and str(tx.get('from','')).lower()!=str(r['from']).lower():invalid=True;reasons.append('TX_RECEIPT_FROM_MISMATCH')
        if tx and r.get('to') and str(tx.get('to','')).lower()!=str(r['to']).lower():invalid=True;reasons.append('TX_RECEIPT_TO_MISMATCH')
        seen=set(); transfer_records=[]; trace_targets=set();previous_log_index=-1; liquidity_event=False; coverage_unknown=False; weth_deposit_emitters=set()
        wrapper_proofs=set()
        for x in d.get('weth_wrapper_proofs',[]):
            try:
                evidence=x['evidence'];address=addr(x['address']);digest=hashlib.sha256(json.dumps(evidence,sort_keys=True,separators=(',',':')).encode()).hexdigest()
                if (x.get('verified') is True and x.get('source') and x.get('block_hash')==bh and x.get('sha256')==digest and
                    addr(evidence['address'])==address and evidence.get('chain_id')==4663 and evidence.get('block_hash')==bh and
                    evidence.get('receipt_identity')==[bh,th] and isinstance(evidence.get('code_hash'),str) and len(evidence['code_hash'])==66):wrapper_proofs.add(address)
            except (KeyError,TypeError,ValueError):pass
        for l in r.get('logs',[]):
            try:
                _event_identity(l,r); log_index=hx(l['logIndex'])
                if log_index<=previous_log_index:raise ValueError('receipt logIndex not strictly increasing')
                previous_log_index=log_index;lid=(bh,th,log_index)
                if lid in seen:raise ValueError('duplicate log identity')
                seen.add(lid); topics=l.get('topics',[]);sig=str(topics[0]).lower() if topics else ''
                if sig==TRANSFER:
                    if len(topics)!=3:raise ValueError('Transfer topics count')
                    src,dst=topic_addr(topics[1]),topic_addr(topics[2]);amount=int(words(l.get('data'),1)[0],16);token=addr(l.get('address'))
                    gains[(token,src)]-=amount;gains[(token,dst)]+=amount;transfer_records.append((token,src,dst,amount))
                    if src==ZERO and dst in {addr((tx or {}).get('from')),addr((tx or {}).get('to'))}:
                        if not (token in wrapper_proofs and token in weth_deposit_emitters):
                            invalid=True;liquidity_event=True;reasons.append('ZERO_ADDRESS_MINT_TO_TX_PARTICIPANT')
                if sig in (DEPOSIT,WITHDRAW):
                    if addr(l.get('address')) not in wrapper_proofs or len(topics)!=2 or len(words(l.get('data'),1))!=1:raise ValueError('WETH wrapper event without verified wrapper/ABI')
                    if sig==DEPOSIT:weth_deposit_emitters.add(addr(l.get('address')))
                if sig in LIQUIDITY_TOPICS:
                    liquidity_event=True
                known_pool_emitters={key[1] for key in pmap if len(key)==2}|{key[1] for key in pmap if len(key)==4}
                if topics and addr(l.get('address')) in known_pool_emitters and sig not in (V2,V3,V4,TRANSFER,*LIQUIDITY_TOPICS):
                    coverage_unknown=True;invalid=True;reasons.append('LIQUIDITY_ABI_COVERAGE_UNKNOWN')
                if sig in (V2,V3) and not any(len(key)==2 and key[1]==str(l.get('address','')).lower() for key in pmap):raise ValueError('SWAP_POOL_BINDING_UNKNOWN')
                sw=_swap(l,pmap)
                if sig in (V2,V3) and sw is None:raise ValueError('SWAP_FAMILY_ABI_MISMATCH')
                if sw:
                    swaps.append(sw);pooltouch.add(sw['pool'])
            except Exception as e:
                invalid=True;reasons.append('MALFORMED_OR_UNBOUND_LOG:'+str(e))
        def collect_targets(n,failed=False):
            if not isinstance(n,dict):return
            bad=failed or bool(n.get('error')) or (n.get('status') is not None and hx(n['status'])==0)
            if not bad and n.get('to'):trace_targets.add(addr(n['to']))
            for child in n.get('calls',[]) or []:collect_targets(child,bad)
        if t:collect_targets(t.get('result',t))
        # Every decoded leg needs its matching trace call and exact same-receipt transfers.
        for sw in swaps:
            if sw['pool'].split('|')[0] not in trace_targets:invalid=True;reasons.append('SWAP_TRACE_CALL_UNPROVEN')
            if not any(tok==sw['token_in'] and dst==sw['pool'].split('|')[0] and amt==sw['amount_in'] for tok,src,dst,amt in transfer_records):invalid=True;reasons.append('SWAP_INPUT_TRANSFER_UNPROVEN')
            if not any(tok==sw['token_out'] and src==sw['pool'].split('|')[0] and amt==sw['amount_out'] for tok,src,dst,amt in transfer_records):invalid=True;reasons.append('SWAP_OUTPUT_TRANSFER_UNPROVEN')
        # Trace-native calls are counted once, including verified WETH wrapper calls.
        if t:
            def walk(n,failed=False,root=False):
                if not isinstance(n,dict): return
                fail=failed or bool(n.get('error')) or (n.get('status') is not None and hx(n['status'])==0)
                if root: fail=fail or hx(r.get('status'))!=1
                if not fail and n.get('to'):
                    called=addr(n['to'])
                    for key in pmap:
                        if len(key)==2 and key[0] in ('v2','v3') and key[1]==called:pooltouch.add(called)
                if not fail and str(n.get('type','CALL')).upper() in ('CALL','CREATE','CREATE2','SELFDESTRUCT') and n.get('from') and n.get('to') and n.get('value') is not None and hx(n['value']):
                    src=addr(n['from']);dst=addr(n['to']);v=hx(n['value'])
                    gains[('native',src)]-=v;gains[('native',dst)]+=v;native_gross.append(v)
                for c in n.get('calls',[]) or []:walk(c,fail)
            walk(t.get('result',t),root=True)
            if t.get('result',t).get('beforeEVMTransfers') or t.get('result',t).get('afterEVMTransfers'):invalid=True;reasons.append('TRACE_FEE_TRANSFER_FIELDS_NOT_SUPPORTED')
        else: reasons.append('TRACE_NATIVE_UNKNOWN')
        gas=None; l1_fee=None
        try:
            if r.get('gasUsed') is None or r.get('effectiveGasPrice') is None:raise ValueError()
            gas=hx(r['gasUsed'])*hx(r['effectiveGasPrice'])
        except Exception: reasons.append('GAS_UNKNOWN')
        try:
            if r.get('l1Fee') is None:raise ValueError()
            l1_fee=hx(r['l1Fee'])
        except Exception: reasons.append('L1_DATA_FEE_UNKNOWN')
        ident=[bh,th]
        active_ex={who for (asset,who),value in gains.items() if who in executors and value!=0}
        if tx and str(tx.get('from','')).lower() in executors:active_ex.add(str(tx['from']).lower())
        proof_ok={ex:any(p.get('receipt_identity')==ident and p.get('trace_identity')==ident for p in (proof.get(ex,[]) if isinstance(proof.get(ex,[]),list) else [proof.get(ex,{})])) for ex in active_ex}
        exproof=bool(active_ex) and all(proof_ok.values())
        if not exproof:invalid=True;reasons.append('EXECUTOR_PROOF_MISSING')
        exgain=defaultdict(int)
        for (asset,who),v in gains.items():
            if who in executors:exgain[asset]+=v
        after_gas=dict(exgain) if gas is not None else None;after_fees=None
        if after_gas is not None:after_gas['native']=after_gas.get('native',0)-gas
        if after_gas is not None and l1_fee is not None:
            after_fees=dict(after_gas)
            after_fees['native']=after_fees.get('native',0)-l1_fee
        else:after_fees=None
        # Derive cycle path only from bound ABI values. Human labels/closed_assets are ignored.
        path_ok=len(swaps)>=2 and all(sw['token_in'] and sw['token_out'] for sw in swaps)
        if path_ok:path_ok=all(swaps[i]['token_out']==swaps[i+1]['token_in'] for i in range(len(swaps)-1)) and swaps[-1]['token_out']==swaps[0]['token_in']
        start=swaps[0]['token_in'] if swaps else None; start_gain=exgain.get(start,0) if start else 0
        dust=d.get('declared_dust_raw',{});policy=d.get('dust_policy',{});bounds=policy.get('bounds',{}) if isinstance(policy,dict) else {}
        policy_payload={k:v for k,v in policy.items() if k!='sha256'} if isinstance(policy,dict) else {}
        try:before_block=hx(policy.get('declared_before_block'))<hx(r.get('blockNumber'))
        except Exception:before_block=False
        dust_verified=(policy.get('verified') is True and policy.get('source') and before_block and policy.get('sha256')==hashlib.sha256(json.dumps(policy_payload,sort_keys=True,separators=(',',':')).encode()).hexdigest() and bounds==dust)
        if any(int(v)>0 for v in dust.values()) and not dust_verified:reasons.append('DUST_POLICY_UNKNOWN')
        dust_ok=True
        for asset,value in exgain.items():
            if asset != start:
                volume=sum(native_gross) if asset=='native' else sum(int(sw['amount_in']) for sw in swaps if sw['token_in']==asset)+sum(int(sw['amount_out']) for sw in swaps if sw['token_out']==asset)
                cap=max(1,volume//1_000_000)
                allowance=min(int(dust.get(asset,0)) if dust_verified else 0,cap)
                if abs(value)>allowance:dust_ok=False
        # USD uses post-fee executor flows; missing fee evidence keeps the estimate unknown.
        usd=None; usd_reason='USD_UNKNOWN'
        nonzero={asset:value for asset,value in (after_fees or {}).items() if value}
        try:
            if after_fees is None:raise ValueError()
            components=[]
            for asset,value in nonzero.items():
                unit=unit_usd(d,asset,bh)
                if unit is None:raise ValueError()
                price_value,dec=unit
                components.append(Decimal(value)*price_value/(Decimal(10)**dec))
            val=sum(components,Decimal(0))
            if not val.is_finite():raise ValueError()
            usd=str(val);usd_reason='PRICED_SAME_BLOCK_NET_FLOW'
        except (ValueError,KeyError,InvalidOperation): pass
        if liquidity_event:invalid=True;reasons.append('LIQUIDITY_EVENT_PRESENT')
        eligible=bool(not invalid and path_ok and dust_ok and start_gain>0 and len(swaps)>=2 and not liquidity_event and not coverage_unknown)
        if not path_ok:reasons.append('CYCLE_PATH_UNKNOWN_OR_OPEN')
        if not dust_ok:reasons.append('NONSTART_ASSET_NET_EXCEEDS_DECLARED_DUST')
        if start_gain<=0:reasons.append('START_ASSET_NONPOSITIVE')
        hits=arrivals.get((d.get('feed_run_id'),d.get('feed_machine_id'),th),[]) if d.get('feed_run_id') and d.get('feed_machine_id') else [f for (run,m,h),fs in arrivals.items() if h==th for f in fs]
        arrival=hits[0] if len(hits)==1 else None
        trigger_bad=('RECEIPT_TRACE_TX_JOIN_MISSING','TX_IDENTITY_MISMATCH','TRACE_ROOT_','TRACE_NOT_CANONICAL','RECEIPT_NOT_SUCCESS','TX_RECEIPT_','MALFORMED_OR_UNBOUND_LOG')
        trigger_valid=not any(any(reason.startswith(prefix) for prefix in trigger_bad) for reason in reasons)
        row=dict(identity=k,receipt=r,tx=tx,trace=t,swaps=swaps,pools=pooltouch,net=dict(exgain),flow_before_fees=dict(exgain),flow_after_execution_gas=after_gas,net_profit=after_fees,execution_gas_fee=gas,l1_data_fee=l1_fee,fee_coverage={'execution_gas':'KNOWN' if gas is not None else 'UNKNOWN','l1_data_fee':'KNOWN' if l1_fee is not None else 'UNKNOWN'},start_asset=start,start_gain=start_gain,profit_usd=usd,usd_status=usd_reason,eligible=eligible,invalid=invalid,trigger_valid=trigger_valid,reasons=reasons,arrival=arrival)
        rows.append(row); receipt_rows.append(row)
    # Candidate touch txs may be unprofitable; only identity-valid swap evidence is needed for a trigger.
    byid={x['identity']:x for x in rows}; arbs=[]
    for x in rows:
        if not x['eligible']:continue
        arr=x['arrival']; candidates=[]; amb=False
        if arr:
            feedkey=(arr.get('run_id'),arr.get('machine_id'))
            for y in rows:
                if y is x or not (y['pools'] & x['pools']) or not y['arrival'] or not y['trigger_valid']:continue
                same=y['identity'][0]==x['identity'][0]
                prev=False
                if not same:
                    child=blocks.get(x['identity'][0]);parent=blocks.get(y['identity'][0])
                    prev=bool(child and parent and hx(y['receipt']['blockNumber'])+1==hx(x['receipt']['blockNumber']) and str(child.get('parentHash','')).lower()==y['identity'][0])
                if not (same or prev):continue
                ya=y['arrival']
                if (ya.get('run_id'),ya.get('machine_id'))!=feedkey or not feed_edge_valid(ya,arr):continue
                if int(ya['seq'])==int(arr['seq']):amb=True;continue
                dt=int(arr['mono_ns'])-int(ya['mono_ns'])
                if dt>0:candidates.append((int(ya['mono_ns']),dt,y))
            tr=max(candidates,key=lambda z:z[0]) if candidates else None
        else:tr=None
        bindings=[]
        for _,_,meta in pmap.values():
            if any(pool==str(meta.get('address','')).lower() or pool.startswith(str(meta.get('manager','')).lower()+'|') for pool in x['pools']):bindings.append(meta)
        hooks=[p.get('hook_status') for p in bindings if p.get('kind')=='v4']
        hook_status=('unknown' if any(h not in ('hooked','no_hook') for h in hooks) else hooks[0] if hooks else 'not_applicable')
        tiers={p.get('pool_tier') for p in bindings if p.get('pool_tier')}
        pool_tier=next(iter(tiers)) if len(tiers)==1 else 'UNKNOWN'
        band='UNKNOWN'; bands=d.get('amount_bands_raw',{}).get(x['start_asset'],[])
        principal_raw=int(x['swaps'][0]['amount_in']);unit=unit_usd(d,x['start_asset'],x['identity'][0]);principal_usd=str(Decimal(principal_raw)*unit[0]/(Decimal(10)**unit[1])) if unit else None
        try:
            amount=principal_raw;cuts=sorted((int(z['max']),str(z['label'])) for z in bands)
            band=next((label for upper,label in cuts if amount<=upper),'above_max') if cuts else 'UNKNOWN'
        except Exception: pass
        arbs.append({'tx_hash':x['identity'][1],'legs':len(x['swaps']),'hook_status':hook_status,'pool_tier':pool_tier,'amount_band':band,'start_asset':x['start_asset'],'amount_raw':principal_raw,'amount_usd':principal_usd,'start_net_gain_raw':x['start_gain'],'flow_before_fees':x['flow_before_fees'],'flow_after_execution_gas':x['flow_after_execution_gas'],'net_profit':x['net_profit'],'execution_gas_fee':x['execution_gas_fee'],'l1_data_fee':x['l1_data_fee'],'fee_coverage':x['fee_coverage'],'profit_native':x['net_profit'],'profit_usd':x['profit_usd'],'usd_status':x['usd_status'],'delta_ms':(tr[1]/1e6 if tr else None),'trigger_hash':tr[2]['identity'][1] if tr else None,'trigger_status':'CANDIDATE_NOT_CAUSAL' if tr else ('SAME_FRAME_UNORDERED' if amb else 'UNKNOWN')})
    deltas=[a['delta_ms'] for a in arbs if a['delta_ms'] is not None]
    probe_deltas=defaultdict(list);probe_by_trigger=defaultdict(dict);probe_rows=[]
    for probe in d.get('probes',[]):
        route=str(probe.get('route','')).lower();th=str(probe.get('trigger_hash','')).lower();ph=str(probe.get('probe_hash','')).lower()
        if route not in ('official','br') or not th or not ph:probe_rows.append({'status':'UNKNOWN','reason':'PROBE_PAIR_IDENTITY_MISSING'});continue
        tfs=[f for (run,m,h),fs in arrivals.items() if h==th for f in fs];pfs=[f for (run,m,h),fs in arrivals.items() if h==ph for f in fs]
        if len(tfs)!=1 or len(pfs)!=1:probe_rows.append({'status':'UNKNOWN','route':route,'reason':'PROBE_OR_TRIGGER_FEED_ARRIVAL_NOT_UNIQUE'});continue
        tf,pf=tfs[0],pfs[0]
        if (tf['run_id'],tf['machine_id'])!=(pf['run_id'],pf['machine_id']) or int(tf['seq'])==int(pf['seq']) or not feed_edge_valid(tf,pf):probe_rows.append({'status':'UNKNOWN','route':route,'reason':'PROBE_PAIR_CLOCK_OR_FRAME_UNKNOWN'});continue
        dt=int(pf['mono_ns'])-int(tf['mono_ns'])
        if dt<=0:probe_rows.append({'status':'UNKNOWN','route':route,'reason':'PROBE_NOT_STRICTLY_AFTER_TRIGGER'});continue
        probe_deltas[route].append(dt/1e6);probe_by_trigger[th][route]=dt/1e6;probe_rows.append({'status':'KNOWN','route':route,'trigger_hash':th,'probe_hash':ph,'delta_ms':dt/1e6,'ack_ignored':probe.get('ack') is not None})
    ours=list(probe_deltas['official'])+list(probe_deltas['br']);ours50=q(ours,.5);ours90=q(ours,.9);comp50=q(deltas,.5)
    paired=[(v['br'],v['official']) for _,v in sorted(probe_by_trigger.items()) if 'br' in v and 'official' in v]
    diffs=[br_delta-off_delta for br_delta,off_delta in paired];n_sign=sum(x!=0 for x in diffs);neg=sum(x<0 for x in diffs);k=min(neg,n_sign-neg)
    pvalue=min(1.0,2*sum(math.comb(n_sign,i) for i in range(k+1))/(2**n_sign)) if n_sign else None
    route_verdict='UNKNOWN' if len(paired)<25 else ('BR_SIGNIFICANTLY_FASTER' if pvalue is not None and pvalue<.05 and q(diffs,.5)<0 else 'BR_NOT_SIGNIFICANTLY_FASTER')
    # Keep raw-principal denominators per asset. Aggregate unlike assets only after same-block price conversion.
    byasset=defaultdict(list)
    for a in arbs:
        byasset[a['start_asset']].append(a)
    weighted_rows=[]
    for asset,aa in sorted(byasset.items()):
        total=sum(int(a['amount_raw']) for a in aa);known=sum(int(a['amount_raw']) for a in aa if a['delta_ms'] is not None)
        num=sum(int(a['amount_raw']) for a in aa if a['delta_ms'] is not None and ours90 is not None and a['delta_ms']>ours90)
        usd_total=sum(Decimal(a['amount_usd']) for a in aa if a['amount_usd'] is not None);usd_known=sum(Decimal(a['amount_usd']) for a in aa if a['amount_usd'] is not None and a['delta_ms'] is not None)
        weighted_rows.append({'asset':asset,'n':len(aa),'principal_raw_total':total,'principal_raw_delta_known':known,'principal_raw_delta_unknown':total-known,'amount_coverage':known/total if total else None,'principal_usd_total':str(usd_total) if all(a['amount_usd'] is not None for a in aa) else None,'principal_usd_delta_known':str(usd_known),'over_ours_p90_raw':num,'fraction_of_known':num/known if known else None,'status':'DEGENERATE' if len(aa)<5 or not known else 'MEASURED'})
    route_ready=len(probe_deltas['official'])>=25 and len(probe_deltas['br'])>=25
    rule1='UNKNOWN'; measured=[a for a in arbs if a['delta_ms'] is not None and ours90 is not None]
    complete_coverage=len(measured)==len(arbs) and bool(arbs)
    all_asset_tiers_measured=bool(weighted_rows) and all(r['status']=='MEASURED' for r in weighted_rows)
    if route_ready and ours90 is not None and complete_coverage and all_asset_tiers_measured and len({a['start_asset'] for a in arbs})==1 and len(arbs)>=5:
        den=sum(int(a['amount_raw']) for a in arbs);num=sum(int(a['amount_raw']) for a in arbs if a['delta_ms']>ours90)
        rule1='TRUE' if den and num/den>=.20 else 'FALSE'
    elif route_ready and ours90 is not None and complete_coverage and all_asset_tiers_measured and len(arbs)>=5 and all(a['amount_usd'] is not None for a in arbs):
        den=sum(Decimal(a['amount_usd']) for a in arbs);num=sum(Decimal(a['amount_usd']) for a in arbs if a['delta_ms']>ours90)
        if den>0:rule1='TRUE' if num/den>=Decimal('.20') else 'FALSE'
    rule2='UNKNOWN' if not route_ready or len(deltas)<5 or ours50 is None else ('TRUE' if comp50<=ours50 else 'FALSE')
    result='INCONCLUSIVE' if rule1==rule2=='TRUE' else 'SPEED_WIN' if rule1=='TRUE' else 'SPEED_NOT_WIN' if rule2=='TRUE' else 'INSUFFICIENT_EVIDENCE'
    if len(deltas)<5:result='INSUFFICIENT_EVIDENCE_DEGENERATE'
    dim={'legs_2':sum(a['legs']==2 for a in arbs),'legs_3':sum(a['legs']==3 for a in arbs),'legs_4_plus':sum(a['legs']>=4 for a in arbs),'hooked':sum(a['hook_status']=='hooked' for a in arbs),'no_hook':sum(a['hook_status']=='no_hook' for a in arbs),'hook_unknown':sum(a['hook_status']=='unknown' for a in arbs),'hook_not_applicable':sum(a['hook_status']=='not_applicable' for a in arbs),'pool_top':sum(a['pool_tier']=='top' for a in arbs),'pool_bot':sum(a['pool_tier']=='bot' for a in arbs),'pool_tier_unknown':sum(a['pool_tier']=='UNKNOWN' for a in arbs),'amount_bands':{k:sum(a['amount_band']==k for a in arbs) for k in sorted({a['amount_band'] for a in arbs})}}
    def subgroup(rows):
        known=[a['delta_ms'] for a in rows if a['delta_ms'] is not None]
        return {'n':len(rows),'n_delta_known':len(known),'delta_ms':{'p10':q(known,.1),'p50':q(known,.5),'p90':q(known,.9)},'status':'DEGENERATE' if len(rows)<5 or len(known)<5 else 'MEASURED'}
    groupings={'legs':{'2':[a for a in arbs if a['legs']==2],'3':[a for a in arbs if a['legs']==3],'4+':[a for a in arbs if a['legs']>=4]},'hook':{tag:[a for a in arbs if a['hook_status']==tag] for tag in ('hooked','no_hook','unknown','not_applicable')},'pool_tier':{tag:[a for a in arbs if a['pool_tier']==tag] for tag in ('top','bot','UNKNOWN')},'amount_band':{tag:[a for a in arbs if a['amount_band']==tag] for tag in sorted({a['amount_band'] for a in arbs})}}
    distributions={dimension:{tag:subgroup(rows) for tag,rows in groups.items()} for dimension,groups in groupings.items()}
    official=probe_deltas['official'];br=probe_deltas['br']
    conclusion='NOT_MEASURED' if not feed else ('NEGATIVE' if not arbs else 'ELIGIBLE_CANDIDATES_PRESENT')
    return {'status':'NOT_MEASURED' if not feed else 'ANALYZED_INPUT','input_kind':d.get('fixture_notice','unspecified'),'run_manifest_status':d.get('run_manifest_status','PRESENT' if d.get('run_manifest') else 'UNKNOWN'),'n_receipts':len(receipts),'n_eligible_arbs':len(arbs),'conclusion':conclusion,'negative_result_acceptable_expected':True,'coverage_unknown':sum('LIQUIDITY_ABI_COVERAGE_UNKNOWN' in x['reasons'] for x in rows),'n_delta_known':len(deltas),'delta_coverage':len(deltas)/len(arbs) if arbs else None,'delta_ms':{'p10':q(deltas,.1),'p50':comp50,'p90':q(deltas,.9)},'native_flow_coverage':{'known':sum(not x['invalid'] for x in rows),'total':len(rows)},'fee_coverage':{'execution_gas_known':sum(x['execution_gas_fee'] is not None for x in rows),'execution_gas_unknown':sum(x['execution_gas_fee'] is None for x in rows),'l1_data_fee_known':sum(x['l1_data_fee'] is not None for x in rows),'l1_data_fee_unknown':sum(x['l1_data_fee'] is None for x in rows)},'usd_unknown_count':sum(a['profit_usd'] is None for a in arbs),'amount_principal_coverage':{'raw_total_by_asset':{r['asset']:r['principal_raw_total'] for r in weighted_rows},'raw_known_by_asset':{r['asset']:r['principal_raw_delta_known'] for r in weighted_rows},'unknown_delta_principal_by_asset':{r['asset']:r['principal_raw_delta_unknown'] for r in weighted_rows},'unknown_usd_principal_assets':sum(r['principal_usd_total'] is None for r in weighted_rows)},'amount_weighted_by_start_asset':weighted_rows,'pool_binding_unknown_count':len(punknown),'ours_route':{'official_n':len(official),'br_n':len(br),'official_delta_ms':{'p10':q(official,.1),'p50':q(official,.5),'p90':q(official,.9)},'br_delta_ms':{'p10':q(br,.1),'p50':q(br,.5),'p90':q(br,.9)},'paired_trigger_n':len(paired),'paired_median_br_minus_official_ms':q(diffs,.5),'paired_exact_sign_test_p':pvalue,'comparison':route_verdict,'probe_pair_rows':probe_rows},'dimensions':dim,'stratified_deltas':distributions,'rows':arbs,'rejected_receipts':[{'tx_hash':x['identity'][1],'eligible':x['eligible'],'start_asset':x['start_asset'],'start_gain':x['start_gain'],'swaps':x['swaps'],'net':x['net'],'flow_before_fees':x['flow_before_fees'],'flow_after_execution_gas':x['flow_after_execution_gas'],'net_profit':x['net_profit'],'execution_gas_fee':x['execution_gas_fee'],'l1_data_fee':x['l1_data_fee'],'fee_coverage':x['fee_coverage'],'reasons':x['reasons']} for x in receipt_rows if not x['eligible']],'issues':sorted(set(issues+[i for x in rows for i in x['reasons']])), 'decision':{'rule_20pct_over_ours_p90':rule1,'rule_comp_p50_le_ours_p50':rule2,'result':result,'ours_p50_ms':ours50,'ours_p90_ms':ours90,'comp_p50_ms':comp50}}
def main():
    p=argparse.ArgumentParser();src=p.add_mutually_exclusive_group(required=True);src.add_argument('--input');src.add_argument('--capture-run');p.add_argument('--context');p.add_argument('--out',required=True);p.add_argument('--csv');a=p.parse_args()
    if a.capture_run and not a.context:p.error('--context is required with --capture-run')
    data=adapt_collector_capture(a.capture_run,a.context) if a.capture_run else load(a.input)
    r=analyze(data);Path(a.out).parent.mkdir(parents=True,exist_ok=True);Path(a.out).write_text(json.dumps(r,indent=2,sort_keys=True)+'\n')
    if a.csv:
        with open(a.csv,'w',newline='') as f:
            w=csv.DictWriter(f,fieldnames=['tx_hash','legs','hook_status','start_asset','amount_raw','profit_usd','delta_ms','trigger_hash','trigger_status'],extrasaction='ignore');w.writeheader();w.writerows(r['rows'])
    print(json.dumps({k:r[k] for k in ('status','n_receipts','n_eligible_arbs','conclusion','coverage_unknown','fee_coverage','n_delta_known','delta_coverage','decision')},sort_keys=True))
if __name__=='__main__':main()
