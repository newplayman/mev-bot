#!/usr/bin/env python3
"""Create a strictly labeled R041 real-receipt position sample; never infer arbitrage."""
import json, math, statistics
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import r046_blockrank

def hx(v): return int(v,16) if isinstance(v,str) and v.startswith('0x') else int(v)
def q(a,p):
    if not a:return None
    x=sorted(a);z=(len(x)-1)*p;i=math.floor(z);j=math.ceil(z);return x[i]+(x[j]-x[i])*(z-i)
def build(root):
    root=Path(root);ev=root/'ops/t2/liq/T001/R041-LIVE-EVIDENCE'
    canon=json.loads((ev/'canonical-evidence.json').read_text());results=json.loads((ev/'results-r041.json').read_text())['results']
    receipt_by_hash={str(r.get('transactionHash','')).lower():r for r in canon['receipts'].values()}
    block_by_num={hx(b['number']):b for b in canon['canonical_blocks']}
    probes=[];bad=[];probe_pairs=[]
    for row in results:
        th=str(row.get('tx_hash','')).lower();r=receipt_by_hash.get(th)
        try:
            if not r:raise ValueError('receipt missing')
            b=block_by_num[hx(r['blockNumber'])];idx=hx(r['transactionIndex']);members=b['transactions']
            member=members[idx] if idx<len(members) else None
            if (str(b['hash']).lower()!=str(r['blockHash']).lower() or not isinstance(member,dict) or
                str(member.get('hash','')).lower()!=th or hx(member.get('transactionIndex',-1))!=idx or
                str(member.get('blockHash',b['hash'])).lower()!=str(b['hash']).lower() or hx(member.get('blockNumber',b['number']))!=hx(b['number'])):raise ValueError('receipt/full-block transaction identity mismatch')
            t=row.get('trigger_position') or {};k=hx(r['blockNumber'])-hx(t['block_number'])
            trigger=canon['trigger_receipts'].get(str(row.get('nonce')))
            if not trigger:raise ValueError('canonical trigger receipt missing')
            tbn=hx(trigger['blockNumber']);tidx=hx(trigger['transactionIndex']);tb=block_by_num[tbn];tmember=tb['transactions'][tidx]
            if (str(trigger.get('blockHash','')).lower()!=str(tb.get('hash','')).lower() or
                str(trigger.get('transactionHash','')).lower()!=str(tmember.get('hash','')).lower() or
                hx(tmember.get('transactionIndex',-1))!=tidx or hx(t['block_number'])!=tbn or
                (t.get('transaction_index') is not None and hx(t['transaction_index'])!=tidx)):
                raise ValueError('trigger receipt/full-block/position identity mismatch')
            probes.append({'tx_hash':th,'block':hx(r['blockNumber']),'index':idx,'trigger_block':hx(t['block_number']),'trigger_index':t.get('transaction_index'),'k':k,'route':row.get('routes_attempted'),'sample_quality':row.get('sample_quality')})
            if trigger:probe_pairs.append({'trigger_hash':str(trigger.get('transactionHash','')).lower(),'probe_hash':th})
        except Exception as ex:bad.append({'tx_hash':th,'reason':str(ex)})
    inds=[x['index'] for x in probes]
    # Preserve the full canonical block transaction arrays; flattened tx position
    # fields alone cannot prove block membership for the ranker.
    blocks=[{'hash':b['hash'],'number':b['number'],'parentHash':b.get('parentHash'),'transactions':b.get('transactions')} for b in canon['canonical_blocks']]
    transactions=[tx for b in canon['canonical_blocks'] for tx in b.get('transactions',[])]
    rank_input={'blocks':blocks,'transactions':transactions,'receipts':list(canon['receipts'].values()),'accepted_rows':[],'trigger_events':[],'probe_pairs':probe_pairs,'legacy_rows':[]}
    ranked=r046_blockrank.analyze(rank_input)
    k1=sum(x['k']==1 for x in probes)
    opponent_status='UNKNOWN' if not ranked['opponent_k1']['n'] else ranked['opponent_k1']['same_pool_first_rate_status']
    return {'source':'R041-LIVE-EVIDENCE canonical receipts + canonical full blocks + results-r041.json','classification':'REAL_RECEIPT_POSITION_SAMPLE_ONLY','n_submitted_probe_receipts':len(results),'n_receipt_fullblock_joined':len(probes),'n_rejected':len(bad),'our_probe_k1':{'n':k1,'index_p50':q([x['index'] for x in probes if x['k']==1],.5),'index_p90':q([x['index'] for x in probes if x['k']==1],.9)},'all_probe_indices':{'n':len(inds),'p50':q(inds,.5),'p90':q(inds,.9)},'opponent_same_pool_eligible_closures':{'status':opponent_status,'n':ranked['opponent_k1']['n']},'same_pool_first_rate':{'status':opponent_status,'n':ranked['opponent_k1']['n'],'value':ranked['opponent_k1']['same_pool_first_rate']},'winner_criterion':ranked['candidate_winner'],'old_millisecond_delta':ranked['old_delta_ms'],'rank_runpack':ranked,'negative_result_acceptable_expected':True,'probes':probes,'rejected':bad}

if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('--repo',default='.');p.add_argument('--out',required=True);a=p.parse_args();o=build(a.repo);Path(a.out).write_text(json.dumps(o,indent=2,sort_keys=True)+'\n');print(json.dumps({k:o[k] for k in ('n_submitted_probe_receipts','n_receipt_fullblock_joined','our_probe_k1','all_probe_indices','same_pool_first_rate','winner_criterion')},sort_keys=True))
