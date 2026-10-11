#!/usr/bin/env python3
"""Offline, receipt-backed multihop observability scan (R045l)."""
from __future__ import annotations
import argparse, csv, hashlib, importlib.util, json, os
from collections import Counter
from pathlib import Path

ROOT = Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis')
HERE = Path(__file__).resolve().parent
BASE = HERE / 'r045i_settlement_analysis.py'
spec = importlib.util.spec_from_file_location('r045i', BASE)
r045i = importlib.util.module_from_spec(spec); spec.loader.exec_module(r045i)
REVENUE = ROOT/'fleet_revenue_20261004/rpc_cache.jsonl'
TACTICS = ROOT/'fleet_tactics_20261004/rpc_cache.jsonl'
REGISTRY = ROOT/'fleet_revenue_20261004/tools/registry_compact.json'
WATCHLIST = Path('/Volumes/My Passport/Local-Migrations/codex-t2/r044-shadow/20261010T202745Z-formal-frozen/pack/inputs/watchlist.json')
FROZEN = WATCHLIST.parents[2] / 'FROZEN_SHA256.json'
MANIFEST = WATCHLIST.parent / 'INPUTS_MANIFEST.json'
RUN_INVOCATION = WATCHLIST.parents[2] / 'formal/run_invocation.json'
RUN_CONFIG = WATCHLIST.parents[2] / 'formal/run_config.json'
WATCHLIST_SHA = 'cba2118253b05847ef45f3f32a022f307cd54ddf5a9c0dd33a4dee0674ce886f'

def sha(path):
    h=hashlib.sha256()
    with open(path,'rb') as f:
        for b in iter(lambda:f.read(1<<20),b''): h.update(b)
    return h.hexdigest()

def hx(v):
    try: return int(v,16) if isinstance(v,str) and v.startswith('0x') else int(v)
    except Exception: return None

def identity_evidence(receipt, log, txkey):
    missing=[]; conflict=[]
    for f in ('transactionHash','blockNumber','blockHash','transactionIndex'):
        rv=receipt.get(f); lv=log.get(f)
        if rv is None or lv is None: missing.append(f); continue
        if f=='transactionHash': equal=str(rv).lower()==str(lv).lower()==str(txkey).lower()
        else:
            a,b=hx(rv),hx(lv); equal=a is not None and b is not None and a==b
        if not equal: conflict.append(f)
    state='CONFLICT' if conflict else ('UNKNOWN' if missing else 'MATCH')
    return {'status':state,'missing':missing,'conflict':conflict}

def directed(log, info):
    """Return a proven pool->token direction and raw amount tuple, or reason."""
    t0=str(log.get('topics',[None])[0]).lower(); p=log['address'].lower()
    if not info or not (info.get('is_v2') or info.get('is_v3')): return None,'UNKNOWN_POOL_OR_V4'
    if info['is_v2']:
        x,e=r045i.parse_v2_swap(log)
        if e:return None,'MALFORMED_'+e
        ins=[x['amount0In']>0,x['amount1In']>0]; outs=[x['amount0Out']>0,x['amount1Out']>0]
        if sum(ins)!=1 or sum(outs)!=1 or ins.index(True)==outs.index(True): return None,'V2_DIRECTION_AMBIGUOUS'
        i=ins.index(True); o=outs.index(True)
        return {'pool':p,'token_in':info[f'token{i}'],'token_out':info[f'token{o}'],'amount_in':str(x[f'amount{i}In']),'amount_out':str(x[f'amount{o}Out']),'venue':info['venue']},None
    x,e=r045i.parse_v3_swap(log)
    if e:return None,'MALFORMED_'+e
    vals=[x['amount0'],x['amount1']]
    if sum(v>0 for v in vals)!=1 or sum(v<0 for v in vals)!=1:return None,'V3_DIRECTION_AMBIGUOUS'
    i=next(j for j,v in enumerate(vals) if v>0); o=1-i
    return {'pool':p,'token_in':info[f'token{i}'],'token_out':info[f'token{o}'],'amount_in':str(vals[i]),'amount_out':str(-vals[o]),'venue':info['venue']},None

def classify(edges):
    if len(edges)<4:return 'LT4'
    if any(e is None for e in edges):return 'UNKNOWN'
    if any(edges[i]['token_out']!=edges[i+1]['token_in'] for i in range(len(edges)-1)):return 'OTHER_MULTISWAP'
    tokens=[edges[0]['token_in']]+[e['token_out'] for e in edges]
    if tokens[0]!=tokens[-1]:return 'OTHER_MULTISWAP'
    if len(set(e['pool'] for e in edges))!=len(edges) or len(set(tokens[:-1]))!=len(edges):return 'OTHER_MULTISWAP'
    return 'OBSERVED_SIMPLE_CYCLE_GE4'

def reject_reason(edges):
    if any(e is None for e in edges): return 'unknown_direction_pool_or_abi'
    if any(edges[i]['token_out']!=edges[i+1]['token_in'] for i in range(len(edges)-1)): return 'fork_or_disconnected_order'
    tokens=[edges[0]['token_in']]+[e['token_out'] for e in edges]
    if tokens[0]!=tokens[-1]: return 'not_closed'
    if len(set(e['pool'] for e in edges))!=len(edges): return 'repeated_pool_or_multiple_cycle'
    if len(set(tokens[:-1]))!=len(edges): return 'repeated_intermediate_token_or_multiple_cycle'
    return 'unclassified'

def _run(revenue=REVENUE,tactics=TACTICS,registry_path=REGISTRY,outdir=HERE.parent/'out/r045l/data-repair-current',watchlist_path=WATCHLIST):
    outdir=Path(outdir); outdir.mkdir(parents=True,exist_ok=True)
    source_paths=[Path(revenue),Path(tactics)]; source_line={}
    # Preserve source-row identity and SHA; this is a second offline pass over only fixed inputs.
    for path in source_paths:
        with open(path,'rb') as f:
            for n,line in enumerate(f,1):
                try:
                    pair=json.loads(line); value=pair[1]
                    if isinstance(value,dict) and value.get('transactionHash'):
                        source_line.setdefault(str(value['transactionHash']).lower(),[]).append({'source':str(path.resolve()),'line':n,'sha256':hashlib.sha256(line).hexdigest(),'sha256_includes_newline':line.endswith(b'\n')})
                    elif isinstance(value,list):
                        for r in value:
                            if isinstance(r,dict) and r.get('transactionHash'):
                                source_line.setdefault(str(r['transactionHash']).lower(),[]).append({'source':str(path.resolve()),'line':n,'sha256':hashlib.sha256(line).hexdigest(),'sha256_includes_newline':line.endswith(b'\n')})
                except Exception: pass
    audit=r045i.load_receipts_from_rpc_cache([str(p) for p in source_paths]); registry=r045i.load_registry(str(registry_path))
    recs=[]; tx_counts=Counter(); raw_counts=Counter(); rejects=Counter(); rejects['receipt_conflict']=len(audit['conflict_hashes']); blockset=set(); address_counts=Counter(); candidate=[]; raw3=[]
    all_tx={**audit['failed_receipts'],**audit['missing_receipts'],**audit['successful_receipts']}
    for tx,r in all_tx.items():
        status=r.get('status'); logs=r.get('logs',[])
        if hx(r.get('blockNumber')) is not None:blockset.add(hx(r['blockNumber']))
        if tx in audit['conflict_hashes']:rejects['receipt_conflict']+=1;continue
        if status not in ('0x1',1,'1'):
            rejects['failed_or_status_unknown']+=1;continue
        clean,bad,reason=r045i.sanitize_receipt_logs(logs if isinstance(logs,list) else [])
        if bad:rejects['log_'+str(reason or 'unknown_validation_failure')]+=1;continue
        if any(isinstance(l,dict) and l.get('removed') is True for l in clean):
            rejects['removed_log']+=1; continue
        swaps=[]; v4=0
        for l in clean:
            ts=l.get('topics',[]); t=str(ts[0]).lower() if ts else ''
            if t in (r045i.TOPIC_V2_SWAP,r045i.TOPIC_V3_SWAP,r045i.TOPIC_V4_SWAP):
                swaps.append(l)
                if t==r045i.TOPIC_V4_SWAP:v4+=1
        if not swaps:continue
        edges=[]; reasons=[]
        for l in swaps:
            ident=identity_evidence(r,l,tx)
            if ident['status']!='MATCH':
                rejects['identity_'+ident['status'].lower()]+=1
                edges.append(None); reasons.append('IDENTITY_'+ident['status']); continue
            edge,err=directed(l,registry.get(str(l.get('address','')).lower()))
            edges.append(edge); reasons.append(err)
            if err: rejects['swap_'+err.lower()]+=1
        raw=len(swaps); raw_counts[min(raw,6)]+=1
        if raw>=4:
            cls=classify(edges); tx_counts[cls]+=1
            if cls=='OBSERVED_SIMPLE_CYCLE_GE4':
                fr=r.get('from'); to=r.get('to'); gas=hx(r.get('gasUsed')); gp=hx(r.get('effectiveGasPrice'))
                gaswei=str(gas*gp) if gas is not None and gp is not None and gas>=0 and gp>=0 else 'UNKNOWN'
                row={'tx_hash':tx,'classification':cls,'block':str(hx(r.get('blockNumber')) or ''),'tx_index':str(hx(r.get('transactionIndex')) if hx(r.get('transactionIndex')) is not None else 'UNKNOWN'),'identity_evidence':'MATCH_ALL_4_FIELDS_PER_SWAP_LOG','log_indices':','.join(str(hx(l.get('logIndex'))) for l in swaps),'executor_from':fr or 'UNKNOWN','executor_to':to or 'UNKNOWN','gas_native_wei':gaswei,'pool_sequence':'|'.join(e['pool'] for e in edges),'token_sequence':'|'.join([edges[0]['token_in']]+[e['token_out'] for e in edges]),'amounts_raw':'|'.join(e['amount_in']+'>'+e['amount_out'] for e in edges),'raw_swap_logs':json.dumps([{'transactionHash':l.get('transactionHash'),'blockNumber':l.get('blockNumber'),'blockHash':l.get('blockHash'),'transactionIndex':l.get('transactionIndex'),'address':l.get('address'),'logIndex':l.get('logIndex'),'topics':l.get('topics'),'data':l.get('data')} for l in swaps],sort_keys=True),'watchlist_nonhook':'UNKNOWN','economic_status':'UNKNOWN','source_rows':json.dumps(source_line.get(tx,[]),sort_keys=True),'v4_count':v4}
                candidate.append(row)
                if len(edges)==3: raw3.append(row)
                if fr:address_counts[fr.lower()]+=1
            else:
                rejects[reject_reason(edges)]+=1
        elif raw==3:
            # Keep every strict three-swap record as a raw negative for the >=4 edge rule.
            raw3.append({'tx_hash':tx,'classification':classify(edges),'block':str(hx(r.get('blockNumber')) or ''),'tx_index':str(hx(r.get('transactionIndex')) if hx(r.get('transactionIndex')) is not None else 'UNKNOWN'),'identity_evidence':'MATCH_ALL_4_FIELDS_PER_SWAP_LOG' if all(identity_evidence(r,l,tx)['status']=='MATCH' for l in swaps) else 'UNKNOWN_OR_CONFLICT','log_indices':','.join(str(hx(l.get('logIndex'))) for l in swaps),'pool_sequence':'|'.join(e['pool'] if e else 'UNKNOWN' for e in edges),'token_sequence':'|'.join((e['token_in']+'>'+e['token_out']) if e else 'UNKNOWN' for e in edges),'raw_swap_logs':json.dumps([{'transactionHash':l.get('transactionHash'),'blockNumber':l.get('blockNumber'),'blockHash':l.get('blockHash'),'transactionIndex':l.get('transactionIndex'),'address':l.get('address'),'logIndex':l.get('logIndex'),'topics':l.get('topics'),'data':l.get('data')} for l in swaps],sort_keys=True),'source_rows':json.dumps(source_line.get(tx,[]),sort_keys=True),'negative_reason':'3 swaps; not >=4 edges'})
    watch=set(); hooked=set(); watch_meta={}
    watch_sha=''
    if Path(watchlist_path).exists():
        watch_sha=sha(watchlist_path)
        try:
            w=json.load(open(watchlist_path)); watch_meta=w.get('_meta',{}) if isinstance(w,dict) else {}
            pool_map=w.get('pools',{}) if isinstance(w,dict) else {}
            if isinstance(pool_map,dict):
                for key,item in pool_map.items():
                    addr=str(item.get('pool',key) if isinstance(item,dict) else key).lower()
                    if addr.startswith('0x'): watch.add(addr)
                    hooks=str(item.get('hooks','') if isinstance(item,dict) else '').lower()
                    if isinstance(item,dict) and item.get('is_v4') and hooks not in ('','none','null','0x'+'0'*40,'0x0'): hooked.add(addr)
        except Exception: watch=set()
    for row in candidate:
        pools=row['pool_sequence'].split('|'); row['watchlist_pool_membership']='|'.join('HOOKED' if p in hooked else 'IN_POOL_SET' if p in watch else 'OUTSIDE_POOL_SET' for p in pools)
        if not watch: row['watchlist_path_comparison']='UNKNOWN'
        elif any(p in hooked for p in pools): row['watchlist_path_comparison']='HAS_HOOKED_POOL'
        elif all(p in watch for p in pools): row['watchlist_path_comparison']='FULL_NONHOOK_PATH'
        elif any(p in watch for p in pools): row['watchlist_path_comparison']='PARTIAL_POOL_OVERLAP'
        else: row['watchlist_path_comparison']='NO_POOL_OVERLAP'
    route_counts=Counter((x['pool_sequence'],x['token_sequence']) for x in candidate)
    duplicate_route_groups=sum(n>1 for n in route_counts.values())
    duplicate_route_tx=sum(n for n in route_counts.values() if n>1)
    def csvout(name,rows):
        fields=sorted(set().union(*(r.keys() for r in rows))) if rows else ['tx_hash','classification']
        with open(outdir/name,'w',newline='') as f:
            w=csv.DictWriter(f,fieldnames=fields,lineterminator='\n');w.writeheader();w.writerows(rows)
    csvout('candidates_ge4.csv',candidate);csvout('raw3.csv',raw3)
    csvout('candidate_raw_review.csv',candidate[:3] if len(candidate)>=3 else candidate)
    distributions={'raw_swap_tx_count':{str(k):raw_counts[k] for k in range(1,6)}|{'6+':raw_counts[6]},'proven_cycle_edge_count':{str(k):sum(1 for x in candidate if len(x['pool_sequence'].split('|'))==k) for k in range(4,7)},'ge4_classification':dict(tx_counts),'reject_reasons':dict(rejects)}
    blocks=sorted(blockset); gaps=[b-a for a,b in zip(blocks,blocks[1:])]
    compact_audit={k:v for k,v in audit['audit'].items() if k!='complete_block_numbers'}
    economic_status='UNKNOWN' if candidate and any(x['economic_status']=='UNKNOWN' for x in candidate) else ('NO_CANDIDATES' if not candidate else 'UNASSESSED')
    frozen=json.load(open(FROZEN)) if FROZEN.exists() else {}; manifest_sha=sha(MANIFEST) if MANIFEST.exists() else ''
    invocation=json.load(open(RUN_INVOCATION)) if RUN_INVOCATION.exists() else {}; cfg=json.load(open(RUN_CONFIG)) if RUN_CONFIG.exists() else {}
    formal_verified=(watch_sha==WATCHLIST_SHA and frozen.get('pack/inputs/INPUTS_MANIFEST.json')==manifest_sha and frozen.get('pack/inputs/watchlist.json')==watch_sha and invocation.get('watchlist_sha256')==watch_sha and invocation.get('input_manifest_sha256')==manifest_sha)
    pool_info=json.load(open(watchlist_path)).get('_meta',{}).get('boundary_analysis',{}).get('watchlist_pools',{}) if Path(watchlist_path).exists() else {}
    summary={'source_sha256':{str(p):sha(p) for p in source_paths},'source_row_sha256_policy':'SHA256 over exact raw JSONL line bytes, including trailing LF when present; sha256_includes_newline recorded per row','registry_sha256':sha(registry_path),'watchlist_sha256':watch_sha,'watchlist_path':str(watchlist_path),'watchlist_pools_count':len(watch),'watchlist_hooked_count':len(hooked),'watchlist_meta_boundary':pool_info,'frozen_sha256_file':str(FROZEN),'frozen_sha256_file_sha256':sha(FROZEN),'manifest_sha256':manifest_sha,'manifest_frozen_sha256':frozen.get('pack/inputs/INPUTS_MANIFEST.json'),'formal_run_watchlist_path':invocation.get('watchlist'),'formal_watchlist_sha256':invocation.get('watchlist_sha256'),'formal_run_config':cfg,'comparison_config_status':'VERIFIED' if formal_verified else 'COMPARISON_CONFIG_UNVERIFIED','formal_skip_hooked_signals':cfg.get('skip_hooked_signals'),'receipts':compact_audit,'successful_receipt_scope':audit['audit']['successful_receipts_count'],'observed_unique_blocks':len(blocks),'block_min':min(blocks) if blocks else None,'block_max':max(blocks) if blocks else None,'block_gap_count':sum(g>1 for g in gaps),'block_gap_missing_total':sum(g-1 for g in gaps if g>1),'distribution':distributions,'candidate_tx_count':len(candidate),'executor_from_counts':dict(address_counts.most_common()),'duplicate_route_groups':duplicate_route_groups,'duplicate_route_tx':duplicate_route_tx,'raw3_negative_count':len(raw3),'raw3_sample_note':f'{len(raw3)} successful cached transactions with exactly three Swap logs; these do not meet the >=4-edge threshold and are not four-hop candidates','economic_status':economic_status,'economic_conclusion':f"{economic_status}: trace/prestate/balance valuation unavailable; cross-token amounts are not netted; pool log amounts do not establish executor net profit",'scope_note':f"cached receipt scope={audit['audit']['total_dedup_txs']} dedup receipts; not full-chain prevalence; R044 synchronous join unavailable; daily or market-size inference not allowed",'degenerate':{'candidate_ge4':'DEGENERATE' if len(candidate)<3 else 'IN_SAMPLE','raw3':'DEGENERATE' if len(raw3)<3 else 'IN_SAMPLE'}}
    with open(outdir/'summary.json','w') as f:json.dump(summary,f,indent=2,sort_keys=True)
    with open(outdir/'coverage.json','w') as f:json.dump({'receipt_scope':compact_audit,'distributions':distributions,'all_candidates_full_nonhook_path':bool(candidate) and all(x['watchlist_path_comparison']=='FULL_NONHOOK_PATH' for x in candidate),'candidate_watchlist_counts':dict(Counter(x['watchlist_path_comparison'] for x in candidate)),'candidate_pool_membership_counts':dict(Counter(x for row in candidate for x in row['watchlist_pool_membership'].split('|'))),'coverage_interpretation':'pool-address/path-set structural comparison using watchlist.pools; skip_hooked_signals run-config flag recorded separately; no R044 miss claim'},f,indent=2,sort_keys=True)
    with open(outdir/'sources_artifacts_sha256.json','w') as f:
        paths=[Path(__file__),BASE,Path(__file__).parents[1]/'tests/test_r045l_multihop_analysis.py',outdir/'summary.json',outdir/'coverage.json',outdir/'candidates_ge4.csv',outdir/'candidate_raw_review.csv',outdir/'raw3.csv']
        json.dump({str(p):sha(p) for p in paths if p.exists()},f,indent=2,sort_keys=True)
    print(json.dumps({'receipts':compact_audit,'distribution':distributions,'candidate_count':len(candidate),'raw3_negative_count':len(raw3),'block_gap_missing_total':summary['block_gap_missing_total'],'candidate_watchlist_counts':dict(Counter(x['watchlist_path_comparison'] for x in candidate)),'candidate_pool_membership_counts':dict(Counter(x for row in candidate for x in row['watchlist_pool_membership'].split('|'))),'outdir':str(outdir)},sort_keys=True))
    return summary

def run(): return _run()
if __name__=='__main__':
    ap=argparse.ArgumentParser();ap.add_argument('--outdir',default=str(HERE.parent/'out/r045l/data-repair-current'));a=ap.parse_args();_run(outdir=a.outdir)
