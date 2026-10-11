#!/usr/bin/env python3
"""Pre-registered deterministic NAVI transaction evidence sample (no outcome filtering)."""
import datetime as dt,json,pathlib,sys,urllib.parse
sys.path.insert(0,'tools/onchain_research')
from ng2_navi_analyze import parse_events,load_types
from ng2_high_collect import Collector,ROOT,SUI

def main():
    events=parse_events(); bytx={}
    for e in events: bytx.setdefault(e['transaction']['digest'],[]).append(e)
    # Frozen before observing high-pass economics: 20 largest raw collateral_amount values
    # (raw units are heterogeneous, so this is only a deterministic trace-priority stratum)
    # plus 20 evenly spaced unique transactions over the time-sorted population.
    rawrank=sorted(events,key=lambda e:int(e['contents']['json'].get('collateral_amount',0)),reverse=True)
    top=[]
    for e in rawrank:
        d=e['transaction']['digest']
        if d not in top: top.append(d)
        if len(top)==20: break
    chronological=sorted(bytx,key=lambda d:min(x['timestamp'] for x in bytx[d]))
    strat=[chronological[round(i*(len(chronological)-1)/19)] for i in range(20)]
    samples=[]
    for group,digests in (('top_raw_collateral',top),('time_stratified',strat)):
        for d in digests:
            if not any(x['digest']==d for x in samples): samples.append({'digest':d,'stratum':group,'events':bytx[d]})
    c=Collector(); types=load_types()
    for off in range(0,len(samples),10):
        part=samples[off:off+10]
        fields=' '.join(f't{i}: transaction(digest:"{x["digest"]}") {{ digest sender {{ address }} gasInput {{ gasSponsor {{ address }} gasBudget gasPrice }} transactionJson effects {{ timestamp status balanceChangesJson gasEffects {{ gasSummary {{ computationCost storageCost storageRebate nonRefundableStorageFee }} }} }} }}' for i,x in enumerate(part))
        c.get('sui',SUI,{'query':'query { '+fields+' }'})
    # Exact-time DefiLlama marks for only this frozen sample; query at most the 3 needed coin IDs.
    for s in samples:
        e=s['events'][0]; ts=dt.datetime.fromisoformat(e['timestamp'].replace('Z','+00:00')); stamp=int(ts.timestamp())
        ids={'sui:0x2::sui::SUI'}
        for x in s['events']:
            j=x['contents']['json']
            for k in ('collateral_asset','debt_asset'):
                ct=types.get(int(j[k]))
                if ct: ids.add('sui:'+((ct if ct.startswith('0x') else '0x'+ct)))
        url=f'https://coins.llama.fi/prices/historical/{stamp}/{urllib.parse.quote(",".join(sorted(ids)),safe=":,")}?searchWidth=4h'
        c.get('price',url)
    (ROOT/'sample_register.json').write_text(json.dumps({'selection_rule':'20 highest event collateral_amount raw values by unique transaction plus 20 evenly spaced unique transactions in timestamp order; raw asset amounts are not cross-asset comparable; selection is deterministic and does not use USD outcomes','sampled_transactions':[{k:v for k,v in x.items() if k!='events'} for x in samples],'coverage':'sampled events/digests only; no population inference'},indent=2)+'\n')
    print(f'sample_transactions={len(samples)} raw_requests={c.seq} bytes={c.bytes}')
if __name__=='__main__': main()
