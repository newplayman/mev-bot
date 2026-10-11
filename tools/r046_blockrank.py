#!/usr/bin/env python3
"""Receipt/block-position ranking for R046. Offline only; no network code."""
import argparse, json, math, sys
from decimal import Decimal, InvalidOperation
from collections import defaultdict
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import r046_analyze as accepted

MIN_N = 5

def hx(v):
    if isinstance(v, int): return v
    if not isinstance(v, str) or not v: raise ValueError('missing integer')
    return int(v, 16) if v.startswith('0x') else int(v)

def q(xs, p):
    if not xs: return None
    a=sorted(xs); x=(len(a)-1)*p; i=math.floor(x); j=math.ceil(x)
    return a[i]+(a[j]-a[i])*(x-i)

def identity(obj):
    return (str(obj.get('blockHash','')).lower(), str(obj.get('transactionHash',obj.get('hash',''))).lower())

def analyze(data):
    """Input includes canonical blocks, full txs, receipts, and accepted-analyzer rows."""
    issues=[]; receipts={}; transactions={}; blocks={}; rows={}; receipt_conflicts=set(); tx_conflicts=set(); row_conflicts=set()
    for r in data.get('receipts',[]):
        k=identity(r)
        if not all(k): issues.append('RECEIPT_IDENTITY_MISSING_OR_DUPLICATE'); continue
        if k in receipts: issues.append('RECEIPT_IDENTITY_MISSING_OR_DUPLICATE');receipt_conflicts.add(k);continue
        receipts[k]=r
    for tx in data.get('transactions',[]):
        k=identity(tx)
        if not all(k): issues.append('TX_IDENTITY_MISSING_OR_DUPLICATE'); continue
        if k in transactions: issues.append('TX_IDENTITY_MISSING_OR_DUPLICATE');tx_conflicts.add(k);continue
        transactions[k]=tx
    for b in data.get('blocks',[]):
        bh=str(b.get('hash','')).lower()
        if not bh or bh in blocks: issues.append('BLOCK_IDENTITY_MISSING_OR_DUPLICATE'); continue
        blocks[bh]=b
    for row in data.get('accepted_rows',[]):
        k=(str((row.get('identity') or [None,None])[0]).lower(),str((row.get('identity') or [None,None])[1]).lower())
        if not all(k): issues.append('ACCEPTED_ROW_IDENTITY_MISSING_OR_DUPLICATE'); continue
        if k in rows: issues.append('ACCEPTED_ROW_IDENTITY_MISSING_OR_DUPLICATE');row_conflicts.add(k);continue
        rows[k]=row
    for k in row_conflicts: rows.pop(k,None)
    for k in receipt_conflicts: receipts.pop(k,None)
    for k in tx_conflicts: transactions.pop(k,None)
    tx_pos={}; block_members={}
    for bh,b in blocks.items():
        members=b.get('transactions')
        if not isinstance(members,list):
            issues.append('BLOCK_FULL_TRANSACTION_MEMBERSHIP_UNKNOWN'); continue
        seen=set(); valid=True
        for i,member in enumerate(members):
            try:
                if not isinstance(member,dict): raise ValueError()
                mk=(bh,str(member['hash']).lower())
                if mk in seen or mk not in transactions: raise ValueError()
                seen.add(mk)
                if hx(member.get('transactionIndex',i))!=i or str(member.get('blockHash',bh)).lower()!=bh or hx(member.get('blockNumber',b['number']))!=hx(b['number']): raise ValueError()
                tx=transactions[mk]
                if hx(tx['transactionIndex'])!=i or hx(tx['blockNumber'])!=hx(b['number']) or str(tx.get('blockHash','')).lower()!=bh: raise ValueError()
            except Exception: valid=False
        if valid: block_members[bh]=[(bh,str(m['hash']).lower()) for m in members]
        else: issues.append('BLOCK_FULL_TRANSACTION_MEMBERSHIP_UNKNOWN')
    for k,tx in transactions.items():
        try:
            b=blocks[k[0]]; index=hx(tx['transactionIndex'])
            if k[0] not in block_members or str(b.get('hash','')).lower()!=k[0] or hx(tx.get('blockNumber'))!=hx(b['number']): raise ValueError()
            members=b.get('transactions')
            if not isinstance(members,list) or index>=len(members): raise ValueError()
            member=members[index]
            if not isinstance(member,dict) or str(member.get('hash','')).lower()!=k[1]: raise ValueError()
            if hx(member.get('transactionIndex',index))!=index: raise ValueError()
            if str(member.get('blockHash',k[0])).lower()!=k[0] or hx(member.get('blockNumber',b['number']))!=hx(b['number']): raise ValueError()
            tx_pos[k]=(hx(b['number']),index)
        except Exception: issues.append('TX_BLOCK_IDENTITY_UNKNOWN')
    bad_receipts=set(); receipt_by_block_index={}
    for k,r in receipts.items():
        try:
            if k not in tx_pos or hx(r['transactionIndex'])!=tx_pos[k][1] or hx(r['blockNumber'])!=tx_pos[k][0]:
                issues.append('RECEIPT_TX_POSITION_MISMATCH');bad_receipts.add(k)
            if str(r.get('blockHash','')).lower()!=k[0] or str(r.get('transactionHash',r.get('hash',''))).lower()!=k[1]:
                issues.append('RECEIPT_TX_IDENTITY_MISMATCH');bad_receipts.add(k)
            receipt_by_block_index[(k[0],tx_pos[k][1])]=k
        except Exception: issues.append('RECEIPT_TX_POSITION_UNKNOWN');bad_receipts.add(k)
    pmap,punknown=accepted.pool_map(data); issues.extend(x['reason'] for x in punknown)
    swaps_by_pool=defaultdict(set); bad_swap_receipts=set()
    for k,r in receipts.items():
        if k not in tx_pos or k in bad_receipts: continue
        try:
            if hx(r['transactionIndex'])!=tx_pos[k][1] or hx(r['blockNumber'])!=tx_pos[k][0]: continue
            for log in r.get('logs',[]):
                accepted._event_identity(log,r);sw=accepted._swap(log,pmap)
                if sw: swaps_by_pool[sw['pool']].add(k)
        except Exception: issues.append('SWAP_LOG_RECEIPT_JOIN_UNKNOWN');bad_swap_receipts.add(k)
    accepted_eligible={k:r for k,r in rows.items() if r.get('eligible') is True and r.get('trigger_valid') is True}
    unknown_identity_rows=[{'tx_hash':k[1],'reason':'CLOSURE_RECEIPT_OR_CANONICAL_BLOCK_IDENTITY_UNKNOWN'} for k in accepted_eligible if k not in receipts or k not in tx_pos or k in bad_receipts]
    identity_rows={k:r for k,r in accepted_eligible.items() if k in receipts and k in tx_pos and k not in bad_receipts}
    bot_ok=lambda r:isinstance(r.get('bot_identity'),str) and len(r['bot_identity'])==42 and r['bot_identity'].startswith('0x')
    def usd_ok(r):
        try:
            amount=Decimal(str(r.get('amount_usd')))
            return amount.is_finite() and amount>=0
        except (InvalidOperation,ValueError,TypeError):return False
    def legs_ok(r):
        try:return int(r.get('legs'))>=2
        except (ValueError,TypeError):return False
    rankable=lambda r: r.get('hook_status') in ('hooked','no_hook','not_applicable') and bot_ok(r) and usd_ok(r) and r.get('amount_band') not in (None,'UNKNOWN','unknown') and legs_ok(r)
    unknown_rank_rows=sum(not rankable(r) for r in identity_rows.values())
    unknown_rank_details=[{'tx_hash':k[1],'unknown_fields':[f for f,ok in (('hook',r.get('hook_status') in ('hooked','no_hook','not_applicable')),('bot_identity',bot_ok(r)),('amount_usd',usd_ok(r)),('amount_band',r.get('amount_band') not in (None,'UNKNOWN','unknown')),('legs',legs_ok(r))) if not ok]} for k,r in identity_rows.items() if not rankable(r)]
    valid_rows={k:r for k,r in identity_rows.items() if rankable(r)}
    by_block=defaultdict(list)
    for k,row in valid_rows.items():
        by_block[tx_pos[k][0]].append((tx_pos[k][1],k,row))
    events=[]; event_by_closure=defaultdict(set); event_k_by_closure=defaultdict(set)
    source_events=data.get('trigger_events') or derive_trigger_events(data,data.get('accepted_rows',[]))
    # Explicit trigger events are evidence candidates; accepted analyzer row identity
    # selects the nearest trigger, while conflicting candidates quarantine the closure.
    event_keys=set(); emitted=set(); unknown_trigger_rows=[]
    for e in source_events:
        try:
            k=(str(e['block_hash']).lower(),str(e['trigger_hash']).lower()); trigger=receipts[k]
            if k in bad_receipts: raise ValueError('trigger receipt/block position join failed')
            n=hx(trigger['blockNumber']); idx=hx(trigger['transactionIndex']); pool=e.get('pool')
            if not pool or str(trigger.get('blockHash','')).lower()!=k[0]: raise ValueError()
            decoded=[]
            for log in trigger.get('logs',[]):
                accepted._event_identity(log,trigger)
                swap=accepted._swap(log,pmap)
                if swap: decoded.append(swap)
            if sum(x['pool']==pool for x in decoded)!=1: raise ValueError('trigger pool is not a unique receipt-identity-bound decoded Swap')
            event_key=(k,pool,int(e.get('k',1)))
            if event_key not in event_keys:
                events.append((k,n,idx,pool,e));event_keys.add(event_key)
            for ck,crow in valid_rows.items():
                if tx_pos[ck][0]==n+int(e.get('k',1)) and pool in crow.get('pools',[]):
                    event_by_closure[ck].add(k)
                    event_k_by_closure[ck].add(int(e.get('k',1)))
        except Exception as ex:
            issues.append('TRIGGER_BLOCK_OR_SWAP_IDENTITY_UNKNOWN:'+type(ex).__name__)
            try:
                failed_hash=str(e['trigger_hash']).lower();failed_block=str(e['block_hash']).lower();failed_receipt=receipts[(failed_block,failed_hash)]
                failed_target=hx(failed_receipt['blockNumber'])+int(e.get('k',1));failed_pool=str(e.get('pool','')).lower()
                for ck,crow in valid_rows.items():
                    if tx_pos[ck][0]==failed_target and failed_pool in crow.get('pools',[]) and ck not in emitted:
                        emitted.add(ck);unknown_trigger_rows.append({'tx_hash':ck[1],'reason':'TRIGGER_POOL_BINDING_OR_SWAP_IDENTITY_UNKNOWN'})
            except Exception: pass
    opponent=[]; opponent_by_k=defaultdict(list); ours=[]; pairs=[]; strata=defaultdict(lambda:{'opponent':[],'ours':[],'first':0,'eligible':0})
    raw_pairs=[(str(x.get('trigger_hash','')).lower(),str(x.get('probe_hash','')).lower()) for x in data.get('probe_pairs',[])]
    trigger_counts=defaultdict(int);probe_counts=defaultdict(int)
    for th,ph in raw_pairs:
        if th:trigger_counts[th]+=1
        if ph:probe_counts[ph]+=1
    probe_pairs={}
    for th,ph in raw_pairs:
        if not th or not ph or trigger_counts[th]!=1 or probe_counts[ph]!=1:
            issues.append('PROBE_PAIR_IDENTITY_MISSING_OR_DUPLICATE');continue
        probe_pairs[th]=ph
    emitted_by_k=set()
    row_trigger={k:str(r.get('trigger_hash','')).lower() for k,r in valid_rows.items()}
    for k,n,idx,pool,e in events:
        observed_k=int(e.get('k',1))
        for item in by_block.get(n+observed_k,[]):
            oi,ok,row=item
            if pool not in row.get('pools',[]): continue
            selected=row_trigger.get(ok,'')
            candidates=event_by_closure.get(ok,set())
            selected_keys=[candidate for candidate in candidates if candidate[1]==selected]
            if not selected or len(candidates)!=1 or len(selected_keys)!=1:
                if ok not in emitted:
                    emitted.add(ok);unknown_trigger_rows.append({'tx_hash':ok[1],'reason':'MISSING_OR_CONFLICTING_NEAREST_TRIGGER_IDENTITY'})
                continue
            if selected_keys[0]!=k: continue
            identity_ok=ok in receipts and ok in tx_pos
            if not identity_ok: continue
            closure_swaps=set(); closure_identity_bad=False
            for log in receipts[ok].get('logs',[]):
                try:
                    accepted._event_identity(log,receipts[ok]);sw=accepted._swap(log,pmap)
                    if sw: closure_swaps.add(sw['pool'])
                except Exception: closure_identity_bad=True
            if closure_identity_bad or not closure_swaps:
                emitted.add(ok);unknown_trigger_rows.append({'tx_hash':ok[1],'reason':'CLOSURE_SWAP_IDENTITY_OR_POOL_UNKNOWN'});continue
            if pool not in closure_swaps: continue
            if (ok,observed_k) in emitted_by_k: continue
            emitted_by_k.add((ok,observed_k))
            closure_pools=closure_swaps
            # Every preceding tx in the full canonical block must have a matching,
            # identity-bound receipt; otherwise absence of Swap logs is unknowable.
            coverage_ok=True
            for j in range(oi):
                member_key=block_members.get(ok[0],[])[j] if ok[0] in block_members and j<len(block_members[ok[0]]) else None
                rk=receipt_by_block_index.get((ok[0],j))
                if member_key is None or rk!=member_key or rk in bad_receipts or rk in bad_swap_receipts:
                    coverage_ok=False;break
            if not coverage_ok:
                unknown_trigger_rows.append({'tx_hash':ok[1],'reason':'PRECEDING_RECEIPT_COVERAGE_INCOMPLETE','preceding_tx_count':oi})
                continue
            preceding_ids=set()
            for cp in closure_pools:
                preceding_ids.update(txk for txk in swaps_by_pool.get(cp,set()) if txk in tx_pos and tx_pos[txk][0]==n+observed_k and tx_pos[txk][1]<oi)
            preceding=len(preceding_ids)
            first=preceding==0
            entry={'k':observed_k,'block':n+observed_k,'index':oi,'preceding_same_pool_swap_tx_count':preceding,'preceding_swap_identities':[x[1] for x in sorted(preceding_ids)],'lead_tx_count':oi,'pool':pool,'pools':sorted(closure_pools),'legs':row.get('legs'),'hook':row.get('hook_status'),'bot':row.get('bot_identity'),'amount_band':row.get('amount_band','unknown'),'tx_hash':ok[1]}
            entry['same_pool_first']=first;opponent_by_k[observed_k].append(entry)
            if observed_k==1:
                emitted.add(ok);opponent.append(entry)
                key=(row.get('legs'),row.get('hook_status'),row.get('bot_identity','unknown'),row.get('amount_band','unknown'))
                strata[key]['opponent'].append(oi);strata[key]['eligible']+=1;strata[key]['first']+=int(first)
    tx_by_hash=defaultdict(list)
    for tx_key in tx_pos:tx_by_hash[tx_key[1]].append(tx_key)
    unknown_ours=[]
    for trigger_hash,probe_hash in probe_pairs.items():
        try:
            if len(tx_by_hash[trigger_hash])!=1 or len(tx_by_hash[probe_hash])!=1:raise ValueError()
            tk=tx_by_hash[trigger_hash][0];pk=tx_by_hash[probe_hash][0];tn,ti=tx_pos[tk];pn,pi=tx_pos[pk]
            tr=receipts[tk];pr=receipts[pk]
            if tk in bad_receipts or pk in bad_receipts:raise ValueError()
            if pn!=tn+1 or hx(tr['transactionIndex'])!=ti or hx(pr['transactionIndex'])!=pi:raise ValueError()
            ours.append({'block':pn,'index':pi,'lead_tx_count':pi,'trigger_hash':trigger_hash,'probe_hash':probe_hash})
            pairs.append({'trigger_hash':trigger_hash,'probe_hash':probe_hash,'k':pn-tn})
        except Exception: issues.append('PROBE_BLOCK_IDENTITY_UNKNOWN');unknown_ours.append({'trigger_hash':trigger_hash,'probe_hash':probe_hash,'reason':'PROBE_BLOCK_IDENTITY_UNKNOWN'})
    # Accepted closures without a usable analyzer-selected nearest trigger or a
    # validated k=1 event are unknown observations, never zero-position winners.
    known_out_of_k1=[]
    uncertain_hashes={x['tx_hash'] for x in unknown_trigger_rows}
    for ck,row in valid_rows.items():
        if ck not in emitted:
            if ck[1] in uncertain_hashes:
                emitted.add(ck);continue
            selected=row_trigger.get(ck,'');candidates=event_by_closure.get(ck,set());ks=event_k_by_closure.get(ck,set())
            if selected and len(candidates)==1 and next(iter(candidates))[1]==selected and ks and 1 not in ks:
                known_out_of_k1.append({'tx_hash':ck[1],'observed_k':sorted(ks)})
            else:
                reason='MISSING_NEAREST_TRIGGER_IDENTITY' if not selected else 'MISSING_OR_CONFLICTING_NEAREST_TRIGGER_IDENTITY'
                unknown_trigger_rows.append({'tx_hash':ck[1],'reason':reason})
            emitted.add(ck)
    all_oi=[x['index'] for x in opponent]; all_us=[x['index'] for x in ours]
    opp_first=sum(x['same_pool_first'] for x in opponent); first_rate=opp_first/len(opponent) if opponent else None
    comparison=(q(all_us,.5)<=q(all_oi,.5) and first_rate<.60) if all_us and all_oi and first_rate is not None else None
    candidate_status='DEGENERATE' if min(len(all_oi),len(all_us))<MIN_N else ('UNKNOWN' if comparison is None else 'MEASURED')
    groups={}
    for key,v in sorted(strata.items(),key=lambda x:str(x[0])):
        n=len(v['opponent']); groups['|'.join(map(str,key))]={'n':n,'opponent_k1_index_p50':q(v['opponent'],.5),'same_pool_first_rate':v['first']/n if n else None,'status':'DEGENERATE' if n<MIN_N else 'MEASURED'}
    dimensions={}; buckets={field:defaultdict(lambda:{'indices':[],'first':0}) for field in ('legs','hook','bot','amount_band')}
    for row in opponent:
        values={'legs':'4+' if row['legs'] is not None and int(row['legs'])>=4 else str(row['legs']),'hook':str(row['hook']),'bot':str(row['bot']),'amount_band':str(row['amount_band'])}
        for field,label in values.items():
            buckets[field][label]['indices'].append(row['index']);buckets[field][label]['first']+=int(row['same_pool_first'])
    for field,groups0 in buckets.items():
        dimensions[field]={}
        for label,v in sorted(groups0.items()):
            n=len(v['indices']);dimensions[field][label]={'n':n,'opponent_k1_index_p50':q(v['indices'],.5),'same_pool_first_rate':v['first']/n if n else None,'status':'DEGENERATE' if n<MIN_N else 'MEASURED'}
    old=[r.get('legacy_delta_ms_obsolete',r.get('delta_ms')) for r in data.get('legacy_rows',[]) if isinstance(r.get('legacy_delta_ms_obsolete',r.get('delta_ms')),(int,float))]
    route_diffs=[];route_unknown=0
    for pair in data.get('route_pairs',[]):
        try:
            if int(pair.get('k'))!=1:raise ValueError()
            route_diffs.append(hx(pair['official_index'])-hx(pair['br_index']))
        except Exception:route_unknown+=1
    route_status='DEGENERATE' if len(route_diffs)<MIN_N else ('BR_EARLIER_MEDIAN' if q(route_diffs,.5)>0 else ('OFFICIAL_EARLIER_MEDIAN' if q(route_diffs,.5)<0 else 'TIED_MEDIAN'))
    return {'status':'ANALYZED','basis':'BLOCK_RECEIPT_TRANSACTION_INDEX','input_evidence_classification':data.get('fixture_classification',data.get('fixture_notice','UNCLASSIFIED_INPUT')),'old_delta_ms':{'status':'OBSOLETE_DIAGNOSTIC_ONLY','n':len(old),'p10':q(old,.1),'p50':q(old,.5),'p90':q(old,.9),'speed_claim_allowed':False},
      'opponent_by_k':{str(k):{'n':len(v),'index_p50':q([x['index'] for x in v],.5),'same_pool_first_n':sum(x['same_pool_first'] for x in v),'same_pool_first_rate':sum(x['same_pool_first'] for x in v)/len(v) if v else None,'status':'DEGENERATE' if len(v)<MIN_N else 'MEASURED','rows':v} for k,v in sorted(opponent_by_k.items())},'opponent_k1':{'n':len(opponent),'index_p50':q(all_oi,.5),'same_pool_first_n':opp_first,'same_pool_first_rate':first_rate,'same_pool_first_rate_status':'DEGENERATE' if len(opponent)<MIN_N else ('UNKNOWN' if first_rate is None else 'MEASURED'),'rows':opponent},
      'ours_k1':{'n':len(ours),'index_p50':q(all_us,.5),'rows':ours,'unknown_n':len(unknown_ours),'unknown_rows':unknown_ours},'strata':groups,'by_dimension':dimensions,
      'candidate_winner':{'criterion':'ours_k1_index_p50<=opponent_k1_index_p50 AND opponent_same_pool_first_rate<0.60','value':comparison if candidate_status=='MEASURED' else None,'diagnostic_value':comparison,'status':candidate_status,'minimum_n_each_sample':MIN_N},
      'route_br_rank_improvement':{'status':route_status,'n_k1_route_pairs':len(route_diffs),'unknown_pairs':route_unknown,'median_index_improvement':q(route_diffs,.5),'positive_means_br_has_lower_transaction_index':True},
      'known_out_of_k1':{'n':len(known_out_of_k1),'rows':known_out_of_k1},'unknown_opponent_rows':unknown_identity_rows+unknown_trigger_rows,'unknown_opponent_n':len(unknown_identity_rows)+len(unknown_trigger_rows),'unknown_opponent_coverage':{'unknown_n':len(unknown_identity_rows)+len(unknown_trigger_rows),'rankable_identity_n':len(identity_rows),'ranked_k1_n':len(opponent)},'unknown_rank_rows':unknown_rank_rows,'unknown_rank_details':unknown_rank_details,'issues':sorted(set(issues)),'n_degenerate_strata':sum(x['status']=='DEGENERATE' for x in groups.values()),'n_degenerate_dimensions':sum(x['status']=='DEGENERATE' for d in dimensions.values() for x in d.values())}

def derive_trigger_events(data, accepted_rows):
    """Use analyzer-linked trigger txs, canonical trigger receipts and decoded same-pool Swap logs."""
    pmap,_=accepted.pool_map(data); receipt_map={identity(r):r for r in data.get('receipts',[])}; by_hash=defaultdict(list)
    for k,r in receipt_map.items():by_hash[k[1]].append((k,r))
    events=[]
    for row in accepted_rows:
        try:
            opp=tuple(str(x).lower() for x in row['identity']); opp_r=receipt_map[opp]; trigger_hash=str(row['trigger_hash']).lower()
            matches=by_hash[trigger_hash]
            if len(matches)!=1:continue
            tk,tr=matches[0]; n=hx(tr['blockNumber']); k=hx(opp_r['blockNumber'])-n
            decoded=set()
            for log in tr.get('logs',[]):
                accepted._event_identity(log,tr);sw=accepted._swap(log,pmap)
                if sw:decoded.add(sw['pool'])
            for pool in sorted(decoded & set(row.get('pools',[]))):events.append({'trigger_hash':tk[1],'block_hash':tk[0],'pool':pool,'k':k})
        except Exception:continue
    return events

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--input',required=True,help='canonical full-block/read capture JSON');p.add_argument('--accepted-analysis',required=True,help='output from tools/r046_analyze.py');p.add_argument('--out',required=True);a=p.parse_args()
    data=json.loads(Path(a.input).read_text());accepted_out=json.loads(Path(a.accepted_analysis).read_text())
    data['accepted_rows']=accepted_out.get('rows',[]);data['legacy_rows']=accepted_out.get('rows',[])
    if not data.get('trigger_events'): data['trigger_events']=derive_trigger_events(data,data['accepted_rows'])
    result=analyze(data);Path(a.out).parent.mkdir(parents=True,exist_ok=True);Path(a.out).write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')
    print(json.dumps({k:result[k] for k in ('status','opponent_k1','ours_k1','candidate_winner','route_br_rank_improvement','n_degenerate_strata','issues')},sort_keys=True))
if __name__=='__main__': main()
