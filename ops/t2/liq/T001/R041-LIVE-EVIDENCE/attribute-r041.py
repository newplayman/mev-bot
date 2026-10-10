#!/usr/bin/env python3
"""Read-only R038 reconciliation and canonical swap ordering analysis."""
import collections, hashlib, importlib, json, re, sys
from decimal import Decimal
from pathlib import Path

HERE=Path.cwd()
HEX64=re.compile(r"0x[0-9a-fA-F]{64}$")
V3="0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
V4="0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"

def hx(v): return int(v,16) if isinstance(v,str) and v.startswith('0x') else int(v)
def q(xs,p):
    xs=sorted(xs)
    if not xs:return None
    x=(len(xs)-1)*p; lo=int(x); hi=min(lo+1,len(xs)-1)
    return xs[lo]+(xs[hi]-xs[lo])*(x-lo)
def dist(xs): return {'n':len(xs),'p50':q(xs,.5),'p90':q(xs,.9)}
def rows(path): return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]
def load_json(path): return json.loads(path.read_text())

def run(rpc, root=HERE, analyze=None, source_root=None):
    cfg=load_json(root/'r028-live-config.json'); journal_present=(root/'journal-r041-live.jsonl').exists(); results_present=(root/'results-r041.json').exists()
    journal=rows(root/'journal-r041-live.jsonl') if journal_present else []
    results_doc=load_json(root/'results-r041.json') if results_present else {}
    results=results_doc.get('results',[]) if isinstance(results_doc,dict) else results_doc
    before=load_json(root/'account-before.json'); exitdoc=load_json(root/'live-exit.json')
    if source_root is None:
        source_root=next((p for p in (root,*root.parents,HERE,*HERE.parents) if (p/'tools/r037_posthoc_attribution.py').exists()),None)
    if analyze is None:
        if source_root is not None: sys.path.insert(0,str(source_root))
        analyze=importlib.import_module('tools.r037_posthoc_attribution').analyze
    eoa=cfg['eoa'].lower(); sent={}; triggers={}
    for r in journal:
        h=str(r.get('result','')).lower(); n=r.get('nonce')
        if r.get('status') in {'SEND_START','ACK','PENDING'} and HEX64.fullmatch(h): sent.setdefault(n,set()).add(h)
        if r.get('status')=='TRIGGER' and HEX64.fullmatch(h): triggers[n]=h
    own_by_nonce={n:sorted(hs)[0] for n,hs in sent.items()}
    def receipt_position(txh):
        rec=rpc('eth_getTransactionReceipt',[txh])
        if not rec:return None
        num=hx(rec['blockNumber']); block=rpc('eth_getBlockByNumber',[hex(num),True]); idx=hx(rec['transactionIndex'])
        txs=block.get('transactions',[]); tx=txs[idx] if idx<len(txs) else None
        th=tx.get('hash') if isinstance(tx,dict) else tx
        ok=(str(block.get('hash','')).lower()==str(rec.get('blockHash','')).lower() and str(th).lower()==txh.lower())
        return {'receipt':rec,'block':block,'tx':tx,'block_number':num,'index':idx,'canonical':ok}
    # Reconcile only own sent txs and observed trigger txs; RPC is canonical_rpc only.
    own_pos={h:receipt_position(h) for hs in sent.values() for h in hs}
    trig_pos={n:receipt_position(h) for n,h in triggers.items()}
    all_receipts={h:p['receipt'] for h,p in own_pos.items() if p}
    all_receipts.update({p['receipt'].get('transactionHash',triggers[n]):p['receipt'] for n,p in trig_pos.items() if p})
    bal_after=rpc('eth_getBalance',[cfg['eoa'],'latest']); nonce_latest=rpc('eth_getTransactionCount',[cfg['eoa'],'latest']); nonce_pending=rpc('eth_getTransactionCount',[cfg['eoa'],'pending'])
    gas_fee=0; receipt_complete=True; receipts={}; probe_tx_validity={}
    for h,p in own_pos.items():
        if not p or not p['canonical']: receipt_complete=False; continue
        rec=p['receipt']; tx=p['tx']; receipts[h]=rec; gas_fee += hx(rec['gasUsed'])*hx(rec['effectiveGasPrice'])
        good=(rec.get('status')=='0x1' and isinstance(tx,dict) and str(tx.get('from','')).lower()==eoa and str(tx.get('to','')).lower()==eoa and hx(tx.get('value','0x0'))==0 and str(tx.get('input','')).lower()=='0x')
        probe_tx_validity[h]=good
        if not good: receipt_complete=False
    before_bal=int(before['balance_wei']); after_bal=hx(bal_after); delta=before_bal-after_bal
    unknown=sum(r.get('status')=='UNKNOWN' for r in journal)
    pending=set()
    for r in journal:
        k=(r.get('task_run_id',r.get('run_id')),r.get('nonce'))
        if r.get('status') in {'SETTLED','NOT_SENT_DISCARDED'}: pending.discard(k)
        elif r.get('status') in {'ARMED','SIGNED','INTENT','PENDING','SEND_START','UNKNOWN','CANONICAL_WINNER','RECEIPT'}: pending.add(k)
    sent_nonces=set(sent); canonical_sent=sum(1 for p in own_pos.values() if p and p['canonical'])
    budget_usd=Decimal(gas_fee)/Decimal(10**18)*Decimal(str(cfg.get('eth_usd_upper_bound',0)))
    expected_nonce=int(str(before.get('nonce_latest','0x0')),16)+len(sent_nonces)
    recdoc={'journal_present':journal_present,'results_present':results_present,'live_exit':exitdoc,'account_before':before,'account_after':{'balance_wei':str(after_bal),'nonce_latest':nonce_latest,'nonce_pending':nonce_pending},
      'sent_hashes_by_nonce':{str(n):sorted(h) for n,h in sent.items()},'trigger_hashes_by_nonce':{str(n):h for n,h in triggers.items()},
      'canonical_receipt_count':canonical_sent,'sent_hash_count':sum(map(len,sent.values())),'journal_unknown_count':unknown,
      'unresolved_nonce_keys':[list(k) for k in sorted(pending,key=str)],'gas_fee_wei':str(gas_fee),'balance_delta_wei':str(delta),
      'balance_delta_matches_gas':delta==gas_fee,'gas_usd_upper':str(budget_usd),'daily_budget_limit_usd':cfg.get('budget_usd','1'),
      'cumulative_budget_limit_usd':cfg.get('cumulative_budget_usd','3'),'receipt_coverage_complete':receipt_complete,'probe_zero_self_transfer_validity':probe_tx_validity,
      'nonce_latest_equals_pending':nonce_latest==nonce_pending,'expected_nonce_latest':hex(expected_nonce),'nonce_count_matches_sent':hx(nonce_latest)==expected_nonce,'reconciliation_closed':bool(journal_present and receipt_complete and delta==gas_fee and not pending and unknown==0 and nonce_latest==nonce_pending and hx(nonce_latest)==expected_nonce)}
    (root/'reconciliation.json').write_text(json.dumps(recdoc,indent=2)+'\n')
    # Fetch each trigger's canonical 20-block window, and query only its actual Swap identity.
    head=hx(rpc('eth_blockNumber',[])); blocks_by_num={}; attribution=[]; raw_logs_by_trigger={}
    for nonce,th in sorted(triggers.items(),key=lambda x:str(x[0])):
        tp=trig_pos.get(nonce); own=own_by_nonce.get(nonce)
        if not tp or not tp['canonical']:
            attribution.append({'nonce':nonce,'status':'UNKNOWN_TRIGGER_NONCANONICAL','competitors':[]}); continue
        start=tp['block_number']; end=start+20; coverage_end=min(end,head)
        try:
            for bn in range(start,coverage_end+1):
                if bn not in blocks_by_num: blocks_by_num[bn]=rpc('eth_getBlockByNumber',[hex(bn),True])
        except Exception as exc:
            attribution.append({'nonce':nonce,'status':'UNKNOWN_RPC_OR_WINDOW_INCOMPLETE','error':type(exc).__name__,'competitors':[]}); continue
        complete=(coverage_end==end and all(n in blocks_by_num and blocks_by_num[n] for n in range(start,end+1)))
        trig_logs=tp['receipt'].get('logs',[]); identities=[]
        for l in trig_logs:
            topics=l.get('topics',[]); t0=(topics[0] if topics else '').lower()
            if t0==V3: identities.append(('V3',str(l.get('address','')).lower(),None))
            elif t0==V4 and len(topics)>1: identities.append(('V4',str(l.get('address','')).lower(),topics[1].lower()))
        identities=sorted(set(identities)); comp_rows=[]
        if not identities:
            attribution.append({'nonce':nonce,'trigger_hash':th,'trigger_position':{'block':start,'index':tp['index']},'our_tx_hash':own,
                'status':'UNKNOWN_NO_ACTUAL_SWAP_POOL','coverage':{'from_block':start,'through_block':coverage_end,'required_through':end,'complete':complete},'actual_pools':[],'competitors':[]})
            raw_logs_by_trigger[str(nonce)]=[]; continue
        for kind,manager,poolid in identities:
            topic=V3 if kind=='V3' else V4
            topics=[topic] if kind=='V3' else [topic,poolid]
            try:
                filt={'fromBlock':hex(start),'toBlock':hex(coverage_end),'address':manager,'topics':topics}
                logs=rpc('eth_getLogs',[filt]); raw_logs_by_trigger.setdefault(str(nonce),[]).extend(logs)
            except Exception as exc:
                comp_rows.append({'pool_kind':kind,'manager_or_pool':manager,'pool_id':poolid,'status':'UNKNOWN_LOG_QUERY','error':type(exc).__name__}); continue
            candidate_hashes={th.lower()}
            for l in logs:
                if l.get('removed') is False and (not poolid or (len(l.get('topics',[]))>1 and l['topics'][1].lower()==poolid)):
                    candidate_hashes.add(str(l.get('transactionHash','')).lower())
            local=[]; candidate_receipts_ok=True
            for h in candidate_hashes:
                if not HEX64.fullmatch(h): continue
                p=own_pos.get(h) if h in own_pos else None
                if p is None:
                    try: p=receipt_position(h)
                    except Exception: p=None
                if not p or not p['canonical']:
                    if h!=th.lower(): candidate_receipts_ok=False
                    continue
                rec=p['receipt']; all_receipts[h]=rec; tx=p['tx']
                if h==th.lower(): source_logs=rec.get('logs',[])
                else: source_logs=rec.get('logs',[])
                ls=[]
                for l in source_logs:
                    ts=l.get('topics',[]); t0=(ts[0] if ts else '').lower()
                    same=(t0==V3 and kind=='V3' and str(l.get('address','')).lower()==manager) or (t0==V4 and kind=='V4' and str(l.get('address','')).lower()==manager and len(ts)>1 and ts[1].lower()==poolid)
                    if same and l.get('removed') is not True: ls.append(l)
                if h!=th.lower() and not ls: continue
                local.append({'tx_hash':h,'block_number':p['block_number'],'transaction_index':p['index'],'block_hash':p['block']['hash'],
                    'from':tx.get('from','') if isinstance(tx,dict) else '', 'receipt_status':rec.get('status'),'logs':ls})
            # Keep our zero-value self-transfer in the approved analyzer input for canonical position.
            if own and own.lower() not in {x['tx_hash'] for x in local}:
                op=own_pos.get(own.lower())
                if op and op['canonical']:
                    local.append({'tx_hash':own.lower(),'block_number':op['block_number'],'transaction_index':op['index'],'block_hash':op['block']['hash'],
                        'from':eoa,'receipt_status':op['receipt'].get('status'),'logs':[]})
            blocks=[{'number':n,'hash':blocks_by_num[n]['hash'],'transactions':blocks_by_num[n].get('transactions',[])} for n in range(start,coverage_end+1) if n in blocks_by_num]
            doc={'transactions':local,'triggers':[{'tx_hash':th.lower(),'sender':(tp['tx'] or {}).get('from','').lower() if isinstance(tp['tx'],dict) else '', 'trigger_role':'UNKNOWN','our_tx_hash':own or ''}],
                'probe_eoa':eoa,'window_blocks':20,'canonical_blocks':blocks,
                'canonical_coverage':{'from_block':start,'through_block':coverage_end if complete else max(start-1,coverage_end)}}
            try: res=analyze(doc)['results'][0]
            except Exception as exc: res={'status':'UNKNOWN_ANALYZE_ERROR','error':type(exc).__name__}
            if not candidate_receipts_ok: res['status']='UNKNOWN_CANDIDATE_RECEIPT'
            comp_rows.append({'pool_kind':kind,'manager_or_pool':manager,'pool_id':poolid,'actual_pool_identity':[manager,poolid] if kind=='V4' else manager,
                'analysis':res,'window_complete':complete,'candidate_receipts_canonical':candidate_receipts_ok})
        attribution.append({'nonce':nonce,'trigger_hash':th,'trigger_position':{'block':start,'index':tp['index']},'our_tx_hash':own,
            'status':'ANALYZED' if complete else 'UNKNOWN_INCOMPLETE_WINDOW','coverage':{'from_block':start,'through_block':coverage_end,'required_through':end,'complete':complete},'actual_pools':identities,'competitors':comp_rows})
    (root/'canonical-evidence.json').write_text(json.dumps({'receipts':all_receipts,'trigger_receipts':{str(n):p['receipt'] for n,p in trig_pos.items() if p},'canonical_blocks':list(blocks_by_num.values()),'swap_logs_by_trigger':raw_logs_by_trigger},indent=2)+'\n')
    (root/'posthoc-attribution.json').write_text(json.dumps({'causality_claim':False,'window_blocks':20,'results':attribution},indent=2)+'\n')
    # Timing, route evidence and cadence summaries from durable journal/results.
    route_ms=collections.defaultdict(list)
    for r in results:
        for route,ns in r.get('timing_ns',{}).get('send_start_to_ack_ns',{}).items():
            if type(ns) is int: route_ms[route].append(ns/1e6)
    stale=collections.Counter(r.get('stale_reason','UNSPECIFIED') for r in journal if r.get('status')=='TRIGGER_STALE')
    skipped=collections.Counter(r.get('status') for r in journal if str(r.get('status','')).startswith('SKIPPED'))
    starts=collections.defaultdict(set); acks=collections.defaultdict(set)
    for r in journal:
        n=r.get('nonce'); route=r.get('route')
        if r.get('status')=='SEND_START': starts[n].add(route)
        if r.get('status')=='ACK': acks[n].add(route)
    per_nonce={str(n):{'send_start_routes':sorted(x),'ack_routes':sorted(acks[n]),'dual_route':{'eira_az3','blockrazor_us'}<=x and {'eira_az3','blockrazor_us'}<=acks[n]} for n,x in starts.items()}
    start_times={}
    for r in journal:
        if r.get('status')=='SEND_START' and type(r.get('send_start_mono_ns')) is int:
            start_times[r.get('nonce')]=min(start_times.get(r.get('nonce'),r['send_start_mono_ns']),r['send_start_mono_ns'])
    ordered=sorted(start_times.items(),key=lambda x:int(x[0]) if str(x[0]).isdigit() else str(x[0]))
    cadence=[(b[1]-a[1])/1e9 for a,b in zip(ordered,ordered[1:])]
    fsync=[r.get('hotpath_fsync_count') for r in results]
    def timing_values(key): return [r.get('timing_ns',{}).get(key)/1e6 for r in results if type(r.get('timing_ns',{}).get(key)) is int]
    timing_summary={k:dist(timing_values(k)) for k in ['recv_to_decode_ns','decode_to_match_ns','queue_delay_ns','match_to_send_start_ns']}
    timing_summary['arrival_to_send_start_ns']=dist([r['timing_ns'].get('recv_to_send_ns',0)/1e6 for r in results if type(r.get('timing_ns',{}).get('recv_to_send_ns')) is int])
    unknown_attr=sum(str(x.get('status','')).startswith('UNKNOWN') or not x.get('actual_pools') or any(str(c.get('status','')).startswith('UNKNOWN') or str(c.get('analysis',{}).get('status','')).startswith('UNKNOWN') or any(str(y.get('status','')).startswith('UNKNOWN') for y in c.get('analysis',{}).get('competitors',[])) for c in x.get('competitors',[])) for x in attribution)
    no_swap=sum(any(c.get('analysis',{}).get('status')=='NO_SWAP' for c in x.get('competitors',[])) or x.get('status')=='NO_SWAP' for x in attribution)
    own_deltas=[]; own_idxs=[]; comp_deltas=[]; comp_idxs=[]
    for x in attribution:
        for c in x.get('competitors',[]):
            ar=c.get('analysis',{}); op=ar.get('our_position',{})
            if op.get('status')=='CANONICAL_POSITION': own_deltas.append(op.get('delta_blocks')); own_idxs.append(op.get('delta_index'))
            for y in ar.get('competitors',[]):
                if 'delta_blocks' in y: comp_deltas.append(y['delta_blocks']); comp_idxs.append(y.get('delta_index'))
    ledger_path=root/'budget-ledger.json'; ledger=load_json(ledger_path) if ledger_path.exists() else {}
    daily_total=(Decimal(str(ledger.get('today_settled_usd','0')))+budget_usd) if ledger else None
    cumulative_total=(Decimal(str(ledger.get('cumulative_settled_usd','0')))+budget_usd) if ledger else None
    daily_limit=Decimal(str(cfg.get('budget_usd','1'))); cumulative_limit=Decimal(str(cfg.get('cumulative_budget_usd','3')))
    budget_within_limits=(daily_total is not None and cumulative_total is not None and daily_total<=daily_limit and cumulative_total<=cumulative_limit)
    exit_code=exitdoc.get('exit_code',exitdoc.get('returncode',exitdoc.get('code',exitdoc.get('rc'))))
    exit_ok=(exit_code==0)
    accounting_closed=recdoc['reconciliation_closed'] and journal_present and results_present and ledger_path.exists() and budget_within_limits and unknown==0 and not pending and exit_ok
    report={'reconciliation_closed':recdoc['reconciliation_closed'],'exit_code':exit_code,'sent_hash_count':recdoc['sent_hash_count'],'canonical_receipt_count':canonical_sent,
      'gas_fee_wei':str(gas_fee),'balance_delta_wei':str(delta),'gas_usd_upper':str(budget_usd),'daily_budget_total_usd':str(daily_total) if daily_total is not None else 'UNKNOWN_BASELINE','cumulative_budget_total_usd':str(cumulative_total) if cumulative_total is not None else 'UNKNOWN_BASELINE','budget_within_limits':budget_within_limits,
      'unknown_funds_count':unknown,'unresolved_nonce_count':len(pending),'attribution_unknown_count':unknown_attr,'no_swap_count':no_swap,
      'stale_by_reason':dict(stale),'skip_counts':dict(skipped),'hotpath_fsync_values':fsync,'hotpath_all_zero':bool(fsync) and all(x==0 for x in fsync),
      'route_send_to_ack_ms':{k:dist(v) for k,v in route_ms.items()},'per_nonce_routes':per_nonce,'nonce_cadence_seconds':cadence,'cadence_all_at_least_30s':all(x>=30 for x in cadence),
      'timing_ms':timing_summary,'own_delta_block':dist([x for x in own_deltas if x is not None]),'own_index':dist([x for x in own_idxs if x is not None]),'competitor_delta_block':dist(comp_deltas),'competitor_index':dist([x for x in comp_idxs if x is not None]),'accounting_closed':accounting_closed}
    (root/'r041-summary.json').write_text(json.dumps(report,indent=2)+'\n')
    runner_path=root/'scripts/liq_wsnet/r028_trigger_runner.py'
    if not runner_path.exists() and source_root is not None: runner_path=source_root/'scripts/liq_wsnet/r028_trigger_runner.py'
    runner_sha=hashlib.sha256(runner_path.read_bytes()).hexdigest() if runner_path.exists() else 'UNAVAILABLE'
    config_sha=hashlib.sha256((root/'r028-live-config.json').read_bytes()).hexdigest()
    label='[DONE]' if accounting_closed else '[BLOCKED]'
    evidence_path=cfg.get('target_pool_evidence',cfg.get('target_pool_evidence_path','UNKNOWN'))
    lines=[f"{label} R038 只读对账与事后归因。",f"accounting_closed={accounting_closed}; exit_code={exit_code}; funds UNKNOWN={unknown}; unresolved nonce={len(pending)}; attribution UNKNOWN={unknown_attr}; NO_SWAP={no_swap}.",
      f"probe sent={recdoc['sent_hash_count']}; canonical receipts={canonical_sent}; zero-value self-transfer checks={sum(probe_tx_validity.values())}/{len(probe_tx_validity)}.",
      f"fee={gas_fee} wei; balance_delta={delta} wei; equal={delta==gas_fee}; gas upper USD={budget_usd}; daily total={report['daily_budget_total_usd']}; cumulative total={report['cumulative_budget_total_usd']}.",
      f"nonce before={before.get('nonce_latest')}; after latest/pending={nonce_latest}/{nonce_pending}; expected latest={hex(expected_nonce)}.",
      f"own Δblock={report['own_delta_block']}; own Δindex={report['own_index']}; first competitor Δblock={report['competitor_delta_block']}; competitor Δindex={report['competitor_index']}.",
      f"arrival→decode→match→queue→send_start ms p50/p90: {timing_summary}.",
      f"route send→ACK ms p50/p90={report['route_send_to_ack_ms']}; stale={dict(stale)}; skips={dict(skipped)}.",
      f"hotpath fsync all zero={report['hotpath_all_zero']}; per-nonce dual route/cadence={per_nonce}/{cadence}.",
      'Competitor means first later canonical successful Swap by another address in the same actual pool; ordering does not prove causality.',
      'V4 identity is (PoolManager,poolId); incomplete 20-block windows and zero-pool triggers remain UNKNOWN.',
      f"runner SHA256={runner_sha}; config SHA256={config_sha}; pool evidence={evidence_path}; artifacts=reconciliation.json, canonical-evidence.json, posthoc-attribution.json, r041-summary.json."]
    (root/'report-body.txt').write_text('\n'.join(lines[:25])+'\n')
    return report

def main():
    sys.path.insert(0,str(HERE))
    from scripts.liq_wsnet.r011_send_prepare import JsonRpcTransport
    cfg=load_json(HERE/'r028-live-config.json'); transport=JsonRpcTransport(timeout=30)
    source_root=next((p for p in (HERE,*HERE.parents) if (p/'tools/r037_posthoc_attribution.py').exists()),None)
    if source_root is not None: sys.path.insert(0,str(source_root))
    try:
        try:
            result=run(lambda m,p:transport.call(cfg['canonical_rpc'],m,p),source_root=source_root)
            from finish_report import finish
            finish(HERE)
            print(json.dumps({'reconciliation_closed':result['reconciliation_closed'],'sent_hash_count':result['sent_hash_count'],'unknown':result['unknown_funds_count'],'unresolved':result['unresolved_nonce_count']}))
        except Exception as exc:
            rec=HERE/'reconciliation.json'
            if not rec.exists(): rec.write_text(json.dumps({'status':'BLOCKED','error_class':type(exc).__name__},indent=2)+'\n')
            (HERE/'report-body.txt').write_text('[BLOCKED] R038 helper failed during read-only reconciliation/attribution.\n'+f'error_class={type(exc).__name__}; inspect reconciliation.json and preserve all raw inputs.\nNo retry or funds action was performed.\n')
            print(json.dumps({'status':'BLOCKED','error_class':type(exc).__name__}),file=sys.stderr)
            raise
    finally:
        for conn in transport.connections.values(): conn.close()
if __name__=='__main__': main()
