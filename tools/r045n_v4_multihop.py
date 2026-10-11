#!/usr/bin/env python3
"""Offline, receipt-backed V4 poolId and multihop coverage analysis (R045n)."""
from __future__ import annotations
import argparse, csv, hashlib, importlib.util, json, re
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis')
REVENUE = ROOT/'fleet_revenue_20261004/rpc_cache.jsonl'
TACTICS = ROOT/'fleet_tactics_20261004/rpc_cache.jsonl'
REGISTRY = ROOT/'fleet_revenue_20261004/tools/registry_compact.json'
WATCHLIST = Path('/Volumes/My Passport/Local-Migrations/codex-t2/r044-shadow/20261010T202745Z-formal-frozen/pack/inputs/watchlist.json')
EXPECTED_WATCHLIST_SHA = 'cba2118253b05847ef45f3f32a022f307cd54ddf5a9c0dd33a4dee0674ce886f'
EXPECTED_INPUT_SHA = {
    str(REVENUE): '7f4bc40952e2e5bbb400b58cf454be9b6886f273ccfcb80bb07f6871ca346653',
    str(TACTICS): '5c4882897ff3553c28724d1f1bfb1cd7b9ab4b3a7ea56429553899521f72e47a',
    str(REGISTRY): '772a97e347d641d4b8f259139c94c6bcb955666f6f353bc8d5928968758a0fab',
}
MANAGER = '0x8366a39cc670b4001a1121b8f6a443a643e40951'
HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('r045i', HERE/'r045i_settlement_analysis.py')
r045i = importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(r045i)
V4_SIGNATURE = 'Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)'
V4_TOPIC = r045i.get_keccak256(V4_SIGNATURE)

def sha(path):
    h=hashlib.sha256()
    with open(path,'rb') as f:
        for b in iter(lambda:f.read(1<<20),b''): h.update(b)
    return h.hexdigest()

def as_int(v):
    try: return int(v,16) if isinstance(v,str) and v.lower().startswith('0x') else int(v)
    except Exception: return None

def valid_hash(v): return isinstance(v,str) and re.fullmatch(r'0x[0-9a-fA-F]{64}',v) is not None

def signed(word,bits):
    value=word & ((1<<bits)-1)
    return value-(1<<bits) if value & (1<<(bits-1)) else value

def sign_extended(word,bits):
    return word == (signed(word,bits) % (1<<256))

def parse_v4(log):
    """Exact ABI validation; layout is cross-checked by ABI_SOURCES in the output."""
    topics=log.get('topics')
    if not isinstance(topics,list) or len(topics)!=3: return None,'v4_topics_length'
    if str(topics[0]).lower()!=V4_TOPIC: return None,'v4_topic0_mismatch'
    if not isinstance(topics[1],str) or len(topics[1])!=66 or not topics[1].lower().startswith('0x'):
        return None,'v4_pool_id_invalid'
    try: bytes.fromhex(topics[1][2:])
    except ValueError: return None,'v4_pool_id_invalid'
    if not isinstance(topics[2],str) or len(topics[2])!=66 or topics[2][:26].lower()!='0x'+'0'*24:
        return None,'v4_sender_padding_or_length'
    try: bytes.fromhex(topics[2][2:])
    except ValueError: return None,'v4_sender_invalid_hex'
    data=log.get('data')
    if not isinstance(data,str) or not data.startswith('0x') or len(data)!=2+6*64:
        return None,'v4_data_length'
    try: words=[int(data[2+i*64:2+(i+1)*64],16) for i in range(6)]
    except ValueError: return None,'v4_data_hex'
    a0,a1=signed(words[0],128),signed(words[1],128)
    tick=signed(words[4],24)
    if not sign_extended(words[0],128) or not sign_extended(words[1],128): return None,'v4_int128_padding'
    if words[2] >= 1<<160: return None,'v4_uint160_range'
    if words[3] >= 1<<128: return None,'v4_uint128_range'
    if not sign_extended(words[4],24): return None,'v4_int24_padding'
    if words[5] >= 1<<24: return None,'v4_uint24_range'
    return {'pool_id':topics[1].lower(),'sender':'0x'+topics[2][-40:].lower(),'amount0':a0,'amount1':a1,
            'sqrtPriceX96':words[2],'liquidity':words[3],'tick':tick,'fee':words[5]},None

def parse_transfer(log):
    parsed,err=r045i.parse_transfer(log)
    if err:return None,err
    return {'token':str(log.get('address','')).lower(),'from':parsed['from'].lower(),'to':parsed['to'].lower(),'value':parsed['value'],'logIndex':parsed['logIndex']},None

def v4_transfer_sign_evidence(logs, parsed_swaps, receipt=None, tx=None):
    """Experience only: require one known V4 Swap and a clean complete receipt transfer set."""
    v4=[x for x in parsed_swaps if x['parsed'] is not None and x['meta'] is not None and x.get('reason')=='awaiting_sign_evidence']
    if not v4:return {},'NO_V4'
    manager_rows=[]
    for log in logs:
        if str(log.get('address','')).lower()!=MANAGER: continue
        topic=(log.get('topics') or [None])[0]
        manager_rows.append(log)
        if str(topic).lower()!=V4_TOPIC: return {},'SIGN_EVIDENCE_INVALID_MANAGER_OTHER_EVENT'
    # Every V4-topic event in the receipt participates in the gate, including
    # unknown PoolIds, hooked pools, malformed logs, and events from another emitter.
    if len(parsed_swaps)!=1 or len(v4)!=1 or len([x for x in manager_rows if str((x.get('topics') or [None])[0]).lower()==V4_TOPIC])!=1:
        return {},'AGGREGATE_NOT_PER_SWAP_PROOF'
    delta=defaultdict(int)
    for x in v4:
        m=x['meta']; d=x['parsed']
        delta[m['token0'].lower()]+=d['amount0']; delta[m['token1'].lower()]+=d['amount1']
    transfers=defaultdict(int)
    transfers=defaultdict(int); transfer_count=0; transfer_identities=[]
    for log in logs:
        topic=(log.get('topics') or [None])[0]
        if str(topic).lower()!=r045i.TOPIC_TRANSFER: continue
        transfer_count+=1
        t,err=parse_transfer(log)
        if err:return {},'SIGN_EVIDENCE_INVALID_MALFORMED_TRANSFER:'+str(err)
        if log.get('removed') is True:return {},'SIGN_EVIDENCE_INVALID_REMOVED_TRANSFER'
        if receipt is not None:
            missing=[]; conflict=[]
            for field in ('transactionHash','blockNumber','blockHash','transactionIndex'):
                rv,lv=receipt.get(field),log.get(field)
                if rv is None or lv is None: missing.append(field); continue
                if field in ('transactionHash','blockHash') and (not valid_hash(rv) or not valid_hash(lv)):
                    return {},'SIGN_EVIDENCE_INVALID_IDENTITY_CONFLICT:'+field+'_malformed'
                a=str(rv).lower() if field=='transactionHash' or field=='blockHash' else as_int(rv)
                b=str(lv).lower() if field=='transactionHash' or field=='blockHash' else as_int(lv)
                if a is None or b is None or a!=b or (field=='transactionHash' and tx and b!=tx): conflict.append(field)
            if conflict:return {},'SIGN_EVIDENCE_INVALID_IDENTITY_CONFLICT:'+','.join(conflict)
            if missing:return {},'SIGN_EVIDENCE_INVALID_IDENTITY_MISSING:'+','.join(missing)
        transfer_identities.append({'logIndex':t['logIndex'],'transactionHash':log.get('transactionHash'),'blockNumber':log.get('blockNumber'),'blockHash':log.get('blockHash'),'transactionIndex':log.get('transactionIndex'),'token':t['token'],'from':t['from'],'to':t['to'],'value':str(t['value'])})
        if t['to']==MANAGER:transfers[t['token']]+=t['value']
        if t['from']==MANAGER:transfers[t['token']]-=t['value']
    # Diagnostics ride with returned evidence and include all receipt Transfer logs.
    transfers['_audit']={'transfer_count':transfer_count,'manager_net':{k:str(v) for k,v in transfers.items()},'identities':transfer_identities}
    evidence={}; any_match=False
    audit=transfers.pop('_audit')
    for token,amount in delta.items():
        net=transfers.get(token,0)
        if amount==0 or net==0 or net!=-amount: return {},'TRANSFER_NET_NOT_EXACT_OPPOSITE'
        evidence[token]={'pool_delta':str(amount),'manager_transfer_net':str(net),'exact_opposite':True}
        any_match=True
    evidence['_audit']=audit
    return (evidence,'EXACT_SINGLE_V4_TRANSFER_CORROBORATION' if any_match else 'NO_TRANSFER_CORROBORATION')

def audit_receipt_transfers(logs, receipt, tx):
    rows=[]; net=defaultdict(int); errors=[]
    for log in logs:
        if str((log.get('topics') or [None])[0]).lower()!=r045i.TOPIC_TRANSFER: continue
        parsed,err=parse_transfer(log)
        item={k:log.get(k) for k in ('transactionHash','blockNumber','blockHash','transactionIndex','address','logIndex','topics','data','removed')}
        item['parse_error']=err
        if parsed:
            item.update({'from':parsed['from'],'to':parsed['to'],'value':str(parsed['value'])})
            if parsed['to']==MANAGER:net[parsed['token']]+=parsed['value']
            if parsed['from']==MANAGER:net[parsed['token']]-=parsed['value']
        missing=[];conflict=[]
        for field in ('transactionHash','blockNumber','blockHash','transactionIndex'):
            rv,lv=receipt.get(field),log.get(field)
            if rv is None or lv is None:missing.append(field);continue
            if field in ('transactionHash','blockHash') and (not valid_hash(rv) or not valid_hash(lv)):conflict.append(field);continue
            a=str(rv).lower() if field in ('transactionHash','blockHash') else as_int(rv)
            b=str(lv).lower() if field in ('transactionHash','blockHash') else as_int(lv)
            if a is None or b is None or a!=b or (field=='transactionHash' and b!=tx):conflict.append(field)
        item['identity_missing']=missing;item['identity_conflict']=conflict
        if err or missing or conflict or log.get('removed') is True: errors.append({'logIndex':log.get('logIndex'),'parse_error':err,'identity_missing':missing,'identity_conflict':conflict,'removed':log.get('removed') is True})
        rows.append(item)
    return {'transfer_count':len(rows),'manager_net':{k:str(v) for k,v in net.items()},'source_identities':rows,'errors':errors}

def v2v3_direction(log,meta):
    topic=str(log.get('topics',[None])[0]).lower()
    if meta.get('is_v2'):
        x,e=r045i.parse_v2_swap(log)
        if e:return None,e
        ins=[x['amount0In']>0,x['amount1In']>0]; outs=[x['amount0Out']>0,x['amount1Out']>0]
        if sum(ins)!=1 or sum(outs)!=1 or ins.index(True)==outs.index(True):return None,'V2_DIRECTION_AMBIGUOUS'
        i,o=ins.index(True),outs.index(True)
        return {'pool':str(log['address']).lower(),'pool_key':str(log['address']).lower(),'token_in':meta[f'token{i}'].lower(),'token_out':meta[f'token{o}'].lower(),'venue':meta.get('venue')},None
    if meta.get('is_v3'):
        x,e=r045i.parse_v3_swap(log)
        if e:return None,e
        vals=[x['amount0'],x['amount1']]
        if sum(v>0 for v in vals)!=1 or sum(v<0 for v in vals)!=1:return None,'V3_DIRECTION_AMBIGUOUS'
        i=next(j for j,v in enumerate(vals) if v>0)
        return {'pool':str(log['address']).lower(),'pool_key':str(log['address']).lower(),'token_in':meta[f'token{i}'].lower(),'token_out':meta[f'token{1-i}'].lower(),'venue':meta.get('venue')},None
    return None,'UNKNOWN_POOL_OR_ABI'

def classify(edges):
    if len(edges)<4:return 'LT4'
    if any(e is None for e in edges):return 'DIRECTION_UNKNOWN'
    if any(edges[i]['token_out']!=edges[i+1]['token_in'] for i in range(len(edges)-1)):return 'OTHER_MULTISWAP'
    tokens=[edges[0]['token_in']]+[e['token_out'] for e in edges]
    if tokens[0]!=tokens[-1]:return 'OTHER_MULTISWAP'
    if len({e['pool_key'] for e in edges})!=len(edges) or len(set(tokens[:-1]))!=len(edges):return 'OTHER_MULTISWAP'
    return 'OBSERVED_SIMPLE_CYCLE_GE4'

def _run(revenue=REVENUE,tactics=TACTICS,registry_path=REGISTRY,watchlist_path=WATCHLIST,outdir=Path('out/r045n/data')):
    outdir=Path(outdir)
    # The production corpus is immutable input. A mismatch stops before parsing or outputs.
    provided={str(Path(x).resolve()) for x in (revenue,tactics,registry_path,watchlist_path)}
    for path,expected in EXPECTED_INPUT_SHA.items():
        if str(Path(path).resolve()) in provided and Path(path).exists() and sha(path)!=expected:
            raise ValueError('pinned input SHA mismatch: '+path)
    if sha(watchlist_path)!=EXPECTED_WATCHLIST_SHA: raise ValueError('frozen watchlist SHA mismatch')
    outdir.mkdir(parents=True,exist_ok=True)
    watch=json.load(open(watchlist_path)); pools=watch.get('pools',{})
    # V4 metadata key is the PoolId; the manager address is never a pool key.
    v4meta={str(k).lower():v for k,v in pools.items() if isinstance(v,dict) and v.get('is_v4')}
    registry_raw=json.load(open(registry_path)); registry={}
    for k,v in registry_raw.items():
        if isinstance(v,list) and len(v)>=3:
            registry[str(k).lower()]={'token0':v[0],'token1':v[1],'venue':v[2],
              'is_v2':'v2' in str(v[2]).lower(),'is_v3':'v3' in str(v[2]).lower()}
        elif isinstance(v,dict):registry[str(k).lower()]=v
    metadata_sha={str(Path(watchlist_path).resolve()):sha(watchlist_path),str(Path(registry_path).resolve()):sha(registry_path)}
    sources=[Path(revenue),Path(tactics)]
    source_rows=defaultdict(list)
    for p in sources:
        with open(p,'rb') as f:
            for n,line in enumerate(f,1):
                try:
                    pair=json.loads(line); vals=pair[1]
                    for rec in vals if isinstance(vals,list) else [vals]:
                        if isinstance(rec,dict) and rec.get('transactionHash'):
                            source_rows[str(rec['transactionHash']).lower()].append({'source':str(p.resolve()),'line':n,'sha256':hashlib.sha256(line).hexdigest(),'sha256_includes_newline':line.endswith(b'\n')})
                except Exception:pass
    audit=r045i.load_receipts_from_rpc_cache([str(p) for p in sources])
    alltx={**audit['failed_receipts'],**audit['missing_receipts'],**audit['successful_receipts']}
    out=[]; raw3=[]; exclusions=Counter(); classes=Counter(); lt4_tx_count=0; identity_log_counts=Counter(); v4_stats=Counter()
    for tx,r in alltx.items():
        if tx in audit['conflict_hashes']:
            exclusions['receipt_conflict']+=1;continue
        if r.get('status') not in ('0x1',1,'1'):
            exclusions['failed_or_status_unknown']+=1;continue
        logs,bad,why=r045i.sanitize_receipt_logs(r.get('logs',[]) if isinstance(r.get('logs'),list) else [])
        if bad:exclusions['SIGN_EVIDENCE_INVALID_'+str(why)]+=1;continue
        if any(x.get('removed') is True for x in logs):exclusions['SIGN_EVIDENCE_INVALID_REMOVED_LOG']+=1;continue
        # Every relevant swap must carry complete receipt identity; conflict and missing are distinct exclusions.
        swaps=[]; identities=[]
        for log in logs:
            topics=log.get('topics',[]); topic=str(topics[0]).lower() if topics else ''
            if topic in (r045i.TOPIC_V2_SWAP,r045i.TOPIC_V3_SWAP,V4_TOPIC):
                ident=r045i.identity_evidence(r,log,tx) if hasattr(r045i,'identity_evidence') else None
                # R045i identity helper is local to R045l; apply the four-field rule here.
                missing=[];conflict=[]
                for f in ('transactionHash','blockNumber','blockHash','transactionIndex'):
                    rv,lv=r.get(f),log.get(f)
                    if rv is None or lv is None:missing.append(f);continue
                    if f in ('transactionHash','blockHash') and (not valid_hash(rv) or not valid_hash(lv)):conflict.append(f);continue
                    a=as_int(rv) if f!='transactionHash' else str(rv).lower()
                    b=as_int(lv) if f!='transactionHash' else str(lv).lower()
                    k=tx if f=='transactionHash' else (a if f in ('blockNumber','transactionIndex') else None)
                    if f=='transactionHash':eq=a==b==tx
                    else:eq=a is not None and a==b
                    if not eq:conflict.append(f)
                state='CONFLICT' if conflict else ('UNKNOWN' if missing else 'MATCH')
                if state=='CONFLICT':identity_log_counts['bad']+=1
                elif state=='UNKNOWN':identity_log_counts['unknown']+=1
                identities.append(state)
                swaps.append(log)
        if not swaps:continue
        if 'CONFLICT' in identities:exclusions['swap_identity_conflict_tx']+=1;continue
        if 'UNKNOWN' in identities:exclusions['swap_identity_unknown_tx']+=1;continue
        # Any malformed, removed, or identity-incomplete Transfer in this tx invalidates
        # sign evidence; it cannot silently disappear from the manager flow calculation.
        transfer_invalid=None
        for log in logs:
            if str((log.get('topics') or [None])[0]).lower()!=r045i.TOPIC_TRANSFER: continue
            _,terr=parse_transfer(log)
            if terr: transfer_invalid='SIGN_EVIDENCE_INVALID_MALFORMED_TRANSFER:'+str(terr);break
            if log.get('removed') is True: transfer_invalid='SIGN_EVIDENCE_INVALID_REMOVED_TRANSFER';break
            for field in ('transactionHash','blockNumber','blockHash','transactionIndex'):
                rv,lv=r.get(field),log.get(field)
                if rv is None or lv is None: transfer_invalid='SIGN_EVIDENCE_INVALID_IDENTITY_MISSING:'+field;break
                if field in ('transactionHash','blockHash') and (not valid_hash(rv) or not valid_hash(lv)):
                    transfer_invalid='SIGN_EVIDENCE_INVALID_IDENTITY_CONFLICT:'+field+'_malformed';break
                a=str(rv).lower() if field in ('transactionHash','blockHash') else as_int(rv)
                b=str(lv).lower() if field in ('transactionHash','blockHash') else as_int(lv)
                if a is None or b is None or a!=b or (field=='transactionHash' and b!=tx): transfer_invalid='SIGN_EVIDENCE_INVALID_IDENTITY_CONFLICT:'+field;break
            if transfer_invalid:break
        edges=[]; v4rows=[]
        for log in swaps:
            topic=str(log['topics'][0]).lower(); emitter=str(log.get('address','')).lower()
            if topic==V4_TOPIC:
                v4_stats['topic_seen']+=1
                if emitter!=MANAGER:v4_stats['wrong_manager']+=1;edges.append(None);v4rows.append({'log':log,'parsed':None,'meta':None,'reason':'wrong_manager'});continue
                parsed,err=parse_v4(log)
                if err:v4_stats['malformed_'+err]+=1;edges.append(None);v4rows.append({'log':log,'parsed':None,'meta':None,'reason':err});continue
                meta=v4meta.get(parsed['pool_id'])
                if not meta:v4_stats['unknown_pool_id']+=1;edges.append(None);v4rows.append({'log':log,'parsed':parsed,'meta':None,'reason':'unknown_pool_id'});continue
                if str(meta.get('pool','')).lower()!=parsed['pool_id'] or meta.get('venue')!='uniswap_v4' or not meta.get('token0') or not meta.get('token1'):
                    v4_stats['metadata_mismatch']+=1;edges.append(None);v4rows.append({'log':log,'parsed':parsed,'meta':None,'reason':'metadata_mismatch'});continue
                hooks=meta.get('hooks')
                if hooks is None or str(hooks).strip()=='':
                    v4_stats['hook_unknown']+=1;edges.append(None);v4rows.append({'log':log,'parsed':parsed,'meta':meta,'reason':'hook_unknown'});continue
                hooks=str(hooks).lower()
                if hooks not in ('none','null','0x'+'0'*40,'0x0'):
                    v4_stats['hooked_excluded']+=1;edges.append(None);v4rows.append({'log':log,'parsed':parsed,'meta':meta,'reason':'hooked'});continue
                edges.append(None);v4rows.append({'log':log,'parsed':parsed,'meta':meta,'reason':'awaiting_sign_evidence'})
            else:
                info=registry.get(emitter)
                edge,err=v2v3_direction(log,info) if info else (None,'UNKNOWN_POOL_OR_ABI')
                edges.append(edge)
        corroboration,corroboration_status=v4_transfer_sign_evidence(logs,v4rows,r,tx) if transfer_invalid is None else ({},transfer_invalid)
        # The V4 signed values use trader/caller perspective only when the exact aggregate ERC20 manager flow proves it.
        vi=0
        for i,log in enumerate(swaps):
            if str(log['topics'][0]).lower()!=V4_TOPIC:continue
            row=v4rows[vi];vi+=1
            if edges[i] is not None or row['reason']!='awaiting_sign_evidence':continue
            p=row['parsed'];m=row['meta']; a0,a1=p['amount0'],p['amount1']
            e0=corroboration.get(str(m['token0']).lower());e1=corroboration.get(str(m['token1']).lower())
            if corroboration_status!='EXACT_SINGLE_V4_TRANSFER_CORROBORATION' or not e0 or not e1 or a0==0 or a1==0 or (a0>0)==(a1>0):
                v4_stats['direction_unknown']+=1;continue
            # Transfer into manager is positive; exact opposite of V4 pool delta confirms trader-perspective signs.
            tin,tout=(str(m['token1']).lower(),str(m['token0']).lower()) if a0>0 else (str(m['token0']).lower(),str(m['token1']).lower())
            edges[i]={'pool':p['pool_id'],'pool_key':p['pool_id'],'token_in':tin,'token_out':tout,'venue':'uniswap_v4'}
            v4_stats['direction_transfer_proven']+=1
        count=len(swaps); cls='LT4' if count<4 else classify(edges)
        if count>=4 and cls=='OBSERVED_SIMPLE_CYCLE_GE4' and any(str(x.get('topics',[None])[0]).lower()==V4_TOPIC for x in swaps):
            cls='EMPIRICALLY_CORROBORATED_CYCLE'
        if count<4:lt4_tx_count+=1
        else:classes[cls]+=1
        base_row={'tx_hash':tx,'block':str(as_int(r.get('blockNumber'))),'tx_index':str(as_int(r.get('transactionIndex'))),'swap_count':count,'classification':cls,
             'v4_count':sum(str(x.get('topics',[None])[0]).lower()==V4_TOPIC for x in swaps),
             'pool_sequence':'|'.join(e['pool_key'] if e else 'UNKNOWN' for e in edges),
             'token_sequence':'|'.join(([edges[0]['token_in']]+[e['token_out'] for e in edges]) if all(edges) else []),
             'log_indices':'|'.join(str(as_int(x.get('logIndex'))) for x in swaps),'v4_sign_transfer_evidence':corroboration_status,
             'transfer_audit':json.dumps(audit_receipt_transfers(logs,r,tx),sort_keys=True),
             'raw_transfer_logs':json.dumps([{k:x.get(k) for k in ('transactionHash','blockNumber','blockHash','transactionIndex','address','logIndex','topics','data','removed')} for x in logs if str((x.get('topics') or [None])[0]).lower()==r045i.TOPIC_TRANSFER],sort_keys=True),
             'source_rows':json.dumps(source_rows.get(tx,[]),sort_keys=True),
             'metadata_sources':json.dumps([{'pool_key':(str(x.get('topics',[None,None])[1]).lower() if str(x.get('topics',[None])[0]).lower()==V4_TOPIC else str(x.get('address','')).lower()),
                'source':str(Path(watchlist_path if str(x.get('topics',[None])[0]).lower()==V4_TOPIC else registry_path).resolve()),
                'sha256':metadata_sha[str(Path(watchlist_path if str(x.get('topics',[None])[0]).lower()==V4_TOPIC else registry_path).resolve())]} for x in swaps],sort_keys=True),
             'raw_swap_logs':json.dumps([{k:x.get(k) for k in ('transactionHash','blockNumber','blockHash','transactionIndex','address','logIndex','topics','data')} for x in swaps],sort_keys=True),
             'economic_status':'UNKNOWN'}
        if count==3:raw3.append(base_row)
        if count<4:continue
        out.append(base_row)
    # Prior R045l positive IDs are an acceptance reference only; they are recomputed from L output for membership comparison.
    old_path=Path('out/r045l/data-final-20261011/candidates_ge4.csv')
    old_ids=set()
    if old_path.exists():
        with open(old_path,newline='') as f: old_ids={x['tx_hash'].lower() for x in csv.DictReader(f) if x.get('classification')=='OBSERVED_SIMPLE_CYCLE_GE4'}
    positive={x['tx_hash'] for x in out if x['classification']=='OBSERVED_SIMPLE_CYCLE_GE4'}
    empirical={x['tx_hash'] for x in out if x['classification']=='EMPIRICALLY_CORROBORATED_CYCLE'}
    summary={'input_sha256':{str(p.resolve()):sha(p) for p in [*sources,Path(registry_path),Path(watchlist_path)]},
      'watchlist_expected_sha256':EXPECTED_WATCHLIST_SHA,'v4_event_signature':V4_SIGNATURE,'v4_topic_runtime_keccak':V4_TOPIC,
      'abi_evidence_status':'ABI_LAYOUT_LOCAL_ONLY','primary_sign_semantics':'PRIMARY_SIGN_SEMANTICS_UNVERIFIED',
      'abi_sources':[{'path':'tools/bsc_event_topics.py','sha256':sha(HERE/'bsc_event_topics.py'),'evidence':'local field/index/data layout only'},
                     {'path':'tools/radar_full_scanner.py','sha256':sha(HERE/'radar_full_scanner.py'),'evidence':'local decoder layout only; not official ABI/source evidence'},
                     {'path':'tools/r045i_settlement_analysis.py','sha256':sha(HERE/'r045i_settlement_analysis.py'),'evidence':'runtime keccak and strict receipt/Transfer ABI'},
                     {'path':'tools/incumbent_reaccount.py','sha256':sha(HERE/'incumbent_reaccount.py'),'evidence':'RH V4 account interpretation of positive amount0 as token received; candidate direction additionally gated by exact same-receipt aggregate Transfer net'}],
      'manager':MANAGER,'v4_pool_key':'topic[1] bytes32 PoolId; never manager address','v4_metadata_source':'frozen watchlist pools keyed by PoolId; venue must equal uniswap_v4; token0/token1/hook fields read as source metadata',
      'receipts':audit['audit'],'strict_scope':{'success_receipts':audit['audit']['successful_receipts_count'],'receipt_conflicts':len(audit['conflict_hashes']),'excluded':dict(exclusions),'swap_identity_bad_logs':identity_log_counts['bad'],'swap_identity_unknown_logs':identity_log_counts['unknown']},
      'ge4_input_count':sum(x['swap_count']>=4 for x in out),'classification_counts':dict(classes),'v4_decode_counts':dict(v4_stats),
      'lt4_tx_count':lt4_tx_count,'ge4_swap_count_bins':{k:sum(1 for x in out if x['classification']=='OBSERVED_SIMPLE_CYCLE_GE4' and (str(x['swap_count'])==k if k!='6+' else x['swap_count']>=6)) for k in ('4','5','6+')},
      'strict_positive_unique_tx_count':len(positive),'empirical_cycle_unique_tx_count':len(empirical),
      'prior_l_positive_unique_tx_count':len(old_ids),'prior_l_positive_retained':len(positive&old_ids),'prior_l_positive_missing':sorted(old_ids-positive),
      'new_strict_positive_unique_tx_count':len(positive-old_ids),'new_strict_positive_tx_hashes':sorted(positive-old_ids),
      'reclassified_prior_new_positive_count':sum(1 for x in out if x['tx_hash'] in {'0x35196a6a275dc2aafdd8c46a11d01e2d4bb371f3c4b7954a2bac601a1765b25a','0xb6d2750c30838f60b8b1b91607c465df6ecd6aef4c90b292d87fb35550c3c1f6'} and x['classification']=='EMPIRICALLY_CORROBORATED_CYCLE'),
      'economic_status':'UNKNOWN','economic_reason':'balance/trace/prestate/prices and gas valuation do not establish executor net profit',
      'degenerate':{'new_strict_positive_n_lt_3':len(positive-old_ids)<3,'new_empirical_n_lt_3':len(empirical)<3,'ge4_bucket_n_lt_3':sum(x['swap_count']>=4 for x in out)<3},
      'decision':'empirical-positive' if empirical and not (len(empirical)<3) else ('DEGENERATE_NO_TOTAL_INFERENCE' if len(empirical)<3 else 'negative')}
    with open(outdir/'transactions.csv','w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(out[0]) if out else ['tx_hash','swap_count','classification'],lineterminator='\n');w.writeheader();w.writerows(out)
    with open(outdir/'summary.json','w') as f:json.dump(summary,f,indent=2,sort_keys=True)
    with open(outdir/'abi.json','w') as f:json.dump({'signature':V4_SIGNATURE,'topic0_keccak256_runtime':V4_TOPIC,
      'topics':[{'index':0,'type':'bytes32','name':'event_signature'},{'index':1,'type':'bytes32','name':'id','indexed':True},{'index':2,'type':'address','name':'sender','indexed':True}],
      'data_words':[{'index':0,'type':'int128','name':'amount0'},{'index':1,'type':'int128','name':'amount1'},{'index':2,'type':'uint160','name':'sqrtPriceX96'},
        {'index':3,'type':'uint128','name':'liquidity'},{'index':4,'type':'int24','name':'tick'},{'index':5,'type':'uint24','name':'fee'}],
      'layout_source':summary['abi_sources']},f,indent=2,sort_keys=True)
    coverage={'classification_counts':dict(classes),'v4_decode_counts':dict(v4_stats),'exclusions':dict(exclusions),'status':'DEGENERATE' if summary['degenerate']['new_strict_positive_n_lt_3'] or summary['degenerate']['new_empirical_n_lt_3'] else 'IN_SAMPLE'}
    with open(outdir/'coverage.json','w') as f:json.dump(coverage,f,indent=2,sort_keys=True)
    # Raw3 output contains real, strictly identified 3-swap records, separate from fake fixtures.
    with open(outdir/'raw3.csv','w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=['tx_hash','block','tx_index','swap_count','classification','v4_count','pool_sequence','token_sequence','log_indices','v4_sign_transfer_evidence','transfer_audit','raw_transfer_logs','source_rows','metadata_sources','raw_swap_logs','economic_status'],lineterminator='\n');w.writeheader();w.writerows(raw3)
    # Review the two previously added positives plus one genuinely unknown >=4-swap tx.
    prior_added={'0x35196a6a275dc2aafdd8c46a11d01e2d4bb371f3c4b7954a2bac601a1765b25a','0xb6d2750c30838f60b8b1b91607c465df6ecd6aef4c90b292d87fb35550c3c1f6'}
    review=[x for x in out if x['tx_hash'] in prior_added]
    review.extend(x for x in out if x['classification']=='DIRECTION_UNKNOWN' and x['swap_count']>=4 and x['tx_hash'] not in prior_added)
    review=review[:len(prior_added)+1]
    with open(outdir/'raw_review.csv','w',newline='') as f:
        fields=['tx_hash','block','tx_index','swap_count','classification','v4_count','pool_sequence','token_sequence','log_indices','v4_sign_transfer_evidence','raw_swap_logs','raw_transfer_logs','transfer_audit','source_rows','metadata_sources','economic_status']
        w=csv.DictWriter(f,fieldnames=fields,lineterminator='\n');w.writeheader();w.writerows(review)
    with open(outdir/'source.json','w') as f:json.dump({'paths':[str(x.resolve()) for x in [*sources,Path(registry_path),Path(watchlist_path)]],'sha256':summary['input_sha256'],'source_row_policy':'SHA256 exact raw JSONL line bytes incl LF when present'},f,indent=2,sort_keys=True)
    artifacts={str(p):sha(p) for p in sorted(outdir.iterdir()) if p.is_file() and p.name!='artifact_sha256.json'}
    with open(outdir/'artifact_sha256.json','w') as f:json.dump(artifacts,f,indent=2,sort_keys=True)
    print(json.dumps({'ge4_input_count':summary['ge4_input_count'],'classifications':dict(classes),'v4_decode_counts':dict(v4_stats),'prior_l_positive_retained':summary['prior_l_positive_retained'],'new_strict_positive_unique_tx_count':summary['new_strict_positive_unique_tx_count'],'empirical_cycle_unique_tx_count':summary['empirical_cycle_unique_tx_count'],'exclusions':dict(exclusions),'decision':summary['decision'],'outdir':str(outdir)},sort_keys=True))
    return summary

if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('--outdir',default='out/r045n/data');a=ap.parse_args();_run(outdir=a.outdir)
