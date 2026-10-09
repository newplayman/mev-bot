#!/usr/bin/env python3
"""Build fixed, time-stratified R017 Morpho Base transaction/event sample manifest."""
from __future__ import annotations
import argparse, glob, hashlib, json, random
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

DATA = Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R016')
OUT = Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R017/costs/sample_manifest.json')
WINDOW_START = 1791505102 - 30 * 86400  # exact R016 frozen cutoff, verified below from scan_state
WINDOW_END = 1791505102
BUCKETS = [('lt_100', 0, 100), ('100_1k', 100, 1000), ('1k_10k', 1000, 10000), ('ge_10k', 10000, None)]
SEED = 'R017-BASE-costs-20261009T0040Z'

def load_inputs():
    state = json.loads((DATA/'official_90d/scan_state.json').read_text())
    start, end = int(state['timestamp_gte_30d']), int(state['timestamp_lte'])
    prices_path = DATA/'prices/active_market_prices_page_000.json'
    prices = json.loads(prices_path.read_text())['data']['markets']['items']
    price_by_market = {m['marketId'].lower():m for m in prices}
    rows=[]; raw_sources={}
    for path in sorted((DATA/'official_90d/raw').glob('page_*.json')):
        doc=json.loads(path.read_text())
        raw_sources[path.name]=hashlib.sha256(path.read_bytes()).hexdigest()
        rows.extend(doc.get('data',{}).get('marketTransactions',{}).get('items',[]))
    return start,end,rows,price_by_market,raw_sources

def enrich(row, prices):
    market=row['market']; data=row.get('data') or {}; pm=prices.get(market['marketId'].lower(),{})
    la=market.get('loanAsset') or {}; ca=market.get('collateralAsset') or {}
    loan_price=(pm.get('loanAsset') or {}).get('price') or {}
    collateral_price=(pm.get('collateralAsset') or {}).get('price') or {}
    repaid=int(data.get('repaidAssets') or 0); seized=int(data.get('seizedAssets') or 0)
    loan_usd=loan_price.get('usd'); coll_usd=collateral_price.get('usd')
    repaid_usd=(repaid/(10**int(la.get('decimals',0)))*float(loan_usd)) if loan_usd is not None else None
    seized_usd=(seized/(10**int(ca.get('decimals',0)))*float(coll_usd)) if coll_usd is not None else None
    return {'row':row,'repaid_usd':repaid_usd,'seized_usd':seized_usd,'loan_price':loan_price,'collateral_price':collateral_price}

def pick_stratified(candidates, n, start, end, rng):
    bins=[[] for _ in range(4)]
    span=max(1,end-start)
    for x in candidates:
        i=min(3,max(0,int((int(x['row']['timestamp'])-start)*4/span)))
        bins[i].append(x)
    for b in bins: rng.shuffle(b)
    chosen=[]
    # Round-robin strata, up to five in each bin; fill shortages from remaining bins.
    for _ in range(n):
        choices=[i for i,b in enumerate(bins) if b]
        if not choices: break
        # Prefer the stratum with the largest quota deficit; ties rotate deterministically.
        counts=[sum(1 for x in chosen if min(3,max(0,int((int(x['row']['timestamp'])-start)*4/span)))==i) for i in range(4)]
        i=min(choices,key=lambda j:(counts[j],j))
        chosen.append(bins[i].pop())
    return chosen

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--out',type=Path,default=OUT); args=ap.parse_args()
    start,end,rows,prices,source_hashes=load_inputs()
    dedup={}
    for row in rows:
        if int(row.get('chain',{}).get('id',0))!=8453 or row.get('type')!='Liquidation': continue
        ts=int(row.get('timestamp') or 0)
        if not start<=ts<=end: continue
        tx=str(row.get('txHash','')).lower(); key=(tx,str(row.get('logIndex','')))
        dedup[key]=row
    enriched=[enrich(r,prices) for r in dedup.values()]
    grouped=defaultdict(list)
    for item in enriched:
        usd=item['repaid_usd']
        if usd is None: continue
        for name,lo,hi in BUCKETS:
            if usd>=lo and (hi is None or usd<hi): grouped[name].append(item)
    rng=random.Random(SEED); chosen_tx=set(); selected=[]; bucket_meta={}
    for name,lo,hi in BUCKETS:
        # Distinct transactions are globally unique across bucket targets.
        by_tx=defaultdict(list)
        for x in grouped[name]: by_tx[x['row']['txHash'].lower()].append(x)
        candidates=[]
        for tx,evs in by_tx.items():
            if tx in chosen_tx: continue
            candidates.append(sorted(evs,key=lambda z:(int(z['row'].get('logIndex',0)),z['row']['market']['marketId']))[0])
        picks=pick_stratified(candidates,20,start,end,rng)
        for x in picks:
            chosen_tx.add(x['row']['txHash'].lower())
            selected.append((name,x))
        bucket_meta[name]={'target_distinct_tx':20,'selected_distinct_tx':len(picks),'candidate_distinct_tx_before_global_exclusion':len(by_tx),'current_usd_proxy_range':[lo,hi]}
    # Preserve all events in each selected tx, and identify the target event for each selected bucket.
    selected_ids={(name,str(x['row']['txHash']).lower(),str(x['row'].get('logIndex'))) for name,x in selected}
    all_by_tx=defaultdict(list)
    for x in enriched:
        all_by_tx[str(x['row']['txHash']).lower()].append(x)
    bins=[]; small_targets=[]
    for name,x in selected:
        r=x['row']; tx=r['txHash'].lower()
        batch=[]
        for y in sorted(all_by_tx[tx],key=lambda z:(int(z['row'].get('logIndex',0)),z['row']['market']['marketId'])):
            q=y['row']; batch.append({
                'target_for_bucket': any(a==name and b==tx and c==str(q.get('logIndex')) for a,b,c in selected_ids),
                'event_key':f"{q['txHash'].lower()}:{q.get('logIndex')}",'tx_hash':q['txHash'],'log_index':q.get('logIndex'),
                'block_number':q.get('blockNumber'),'timestamp':q.get('timestamp'),'market_id':q['market'].get('marketId'),
                'borrower':(q.get('user') or {}).get('address'),'liquidator':(q.get('data') or {}).get('liquidator'),
                'loan_asset':q['market'].get('loanAsset'),'collateral_asset':q['market'].get('collateralAsset'),
                'repaid_assets_raw':str((q.get('data') or {}).get('repaidAssets')),'seized_assets_raw':str((q.get('data') or {}).get('seizedAssets')),
                'repaid_usd_current_proxy':y['repaid_usd'],'seized_usd_current_proxy':y['seized_usd'],
                'loan_price_snapshot':y['loan_price'],'collateral_price_snapshot':y['collateral_price'],
                'oracle_address':None,'oracle_source_note':'not present in R016 GraphQL transaction rows'} )
        target=next(e for e in batch if e['target_for_bucket'])
        entry={'bucket':name,'tx_hash':r['txHash'],'target_event_key':target['event_key'],'target_event':target,
               'batch_events':batch,'time_stratum_utc':int((int(r['timestamp'])-start)*4/max(1,end-start)),
               'sample_seed':SEED}
        bins.append(entry)
        if name in ('lt_100','100_1k'): small_targets.append(entry)
    out={'schema_version':1,'task':'R017 Morpho Base costs/net sample manifest','created_utc':datetime.now(timezone.utc).isoformat().replace('+00:00','Z'),
         'chain_id':8453,'window_utc':{'start_epoch':start,'start_utc':datetime.fromtimestamp(start,timezone.utc).isoformat(),'end_epoch':end,'end_utc':datetime.fromtimestamp(end,timezone.utc).isoformat()},
         'selection':{'seed':SEED,'method':'four equal UTC time strata; deterministic per-bucket random shuffle; 20 distinct tx targets per bucket where available; globally no tx reused across buckets; one target event per tx/bucket; all same-tx liquidation events retained in batch_events','bucket_measure':'repaid amount converted using R016 current Asset.price.usd snapshot, not historical price','price_snapshot_source':str(DATA/'prices/active_market_prices_page_000.json'),'price_snapshot_note':'current API spot snapshot only; not historical execution-block value','buckets':bucket_meta},
         'targets':bins,'small_lt_1k_crossline_targets':small_targets[:30],
         'small_lt_1k_crossline_target_count':min(30,len(small_targets)),
         'source_pages':{'directory':str(DATA/'official_90d/raw'),'file_sha256':source_hashes},
         'limitations':['R016 API USD prices are current snapshot, used only for frozen sample bucket strata.','Oracle address absent in selected GraphQL rows; remains null until sourced.','Receipt gas and historical DEX quote are not yet measured.']}
    args.out.parent.mkdir(parents=True,exist_ok=True); args.out.write_text(json.dumps(out,indent=2,sort_keys=True,ensure_ascii=False)+'\n')
    print(f"window={out['window_utc']['start_utc']}..{out['window_utc']['end_utc']} unique_targets={len(bins)} small_lt1k={len(small_targets)} fixed_small_crossline={out['small_lt_1k_crossline_target_count']}")
    print('bucket_counts='+json.dumps({k:v['selected_distinct_tx'] for k,v in bucket_meta.items()},sort_keys=True))
    print(f"manifest={args.out} sha256={hashlib.sha256(args.out.read_bytes()).hexdigest()}")

# Offline evidence analysis; no network access.
def _quantile(values, q):
    vals=sorted(float(v) for v in values if v is not None)
    if not vals: return None
    if len(vals)==1: return vals[0]
    pos=(len(vals)-1)*q; lo=int(pos); hi=min(len(vals)-1,lo+1); f=pos-lo
    return vals[lo]*(1-f)+vals[hi]*f

def analyze_offline(out_dir: Path = OUT.parent):
    import glob
    from decimal import Decimal
    m=json.loads((out_dir/'sample_manifest.json').read_text())
    hist=json.loads(Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R017/rewards/r017_30d_historical_gross_events.json').read_text())
    price_raw=Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-004/R017/rewards/raw/asset_history_30d_hourly.json')
    price_doc=json.loads(price_raw.read_text())
    prices={x['address'].lower():x.get('historicalPriceUsd',[]) for x in price_doc['data']['assets']['items']}
    hist_by={(x.get('txHash','').lower(),str(x.get('event_key',[None,''])[1])):x for x in hist['events']}
    def prior_price(token,ts):
        pts=[(int(p['x']),p['y']) for p in prices.get(token.lower(),[]) if p.get('y') is not None and int(p['x'])<=ts]
        return max(pts,key=lambda x:x[0]) if pts else (None,None)
    receipts={}
    for fp in glob.glob(str(out_dir/'receipt_raw'/'*.json')):
        r=json.loads(Path(fp).read_text()); tx=str(r.get('transactionHash','')).lower()
        if not tx: continue
        fee=None
        try: fee=int(r['gasUsed'],16)*int(r['effectiveGasPrice'],16)+int(r['l1Fee'],16)
        except (KeyError,TypeError,ValueError): pass
        receipts[tx]={'receipt':r,'fee_wei':fee,'fee_components':['gasUsed*effectiveGasPrice','l1Fee'] if fee is not None else None}
    quote_doc=json.loads((out_dir/'quote_probe'/'probe_results.json').read_text())
    quote_by={}
    for row in quote_doc['results']:
        if row.get('label')!='target_summary': continue
        target=row['target']; vals=[q for q in target.get('quotes',[]) if q.get('status')=='success' and q.get('amount_out_raw') is not None]
        if vals:
            best=max(vals,key=lambda q:int(q['amount_out_raw']))
            quote_by[target['event_key']]={'amount_out_raw':str(best['amount_out_raw']),'fee_tier':best['fee'],'request_id':best.get('request_id'),'provider':best.get('provider'),'quote_block':int(target['block']),'quote_kind':'QuoterV2 quoteExactInputSingle at block-end state'}
    rows=[]
    for t in m['targets']:
        e=t['target_event']; tx=t['tx_hash'].lower(); evkey=(tx,str(e['log_index'])); h=hist_by.get(evkey)
        rp=receipts.get(tx,{}); rec=rp.get('receipt',{}); fee=rp.get('fee_wei')
        wts,wusd=prior_price('0x4200000000000000000000000000000000000006',int(e['timestamp']))
        gas_usd=(Decimal(fee)/Decimal(10**18)*Decimal(str(wusd))) if fee is not None and wusd is not None else None
        gross=Decimal(h['gross_reward_usd_proxy']) if h and h.get('gross_reward_usd_proxy') is not None else None
        q=quote_by.get(str(e['event_key']))
        qnet=None; impact=None; quote_gross=None; qmeta=None
        if q:
            loan=e['loan_asset']; coll=e['collateral_asset']; _,lp=prior_price(loan['address'],int(e['timestamp'])); _,cp=prior_price(coll['address'],int(e['timestamp']))
            if lp is not None and cp is not None:
                qout=Decimal(q['amount_out_raw'])/(Decimal(10)**int(loan['decimals']))*Decimal(str(lp))
                repay=Decimal(e['repaid_assets_raw'])/(Decimal(10)**int(loan['decimals']))*Decimal(str(lp))
                seized=Decimal(e['seized_assets_raw'])/(Decimal(10)**int(coll['decimals']))*Decimal(str(cp))
                quote_gross=qout-repay; impact=seized-qout
                if gas_usd is not None: qnet=quote_gross-gas_usd
            qmeta=q
        batch_events=t['batch_events']
        rows.append({'bucket':t['bucket'],'tx_hash':tx,'target_event_key':e['event_key'],'target_event_block':e['block_number'],'target_event_timestamp':e['timestamp'],'batch_event_count':len(batch_events),'tx_from':rec.get('from'),'receipt_status':rec.get('status'),'gas_used':rec.get('gasUsed'),'effective_gas_price':rec.get('effectiveGasPrice'),'l1_fee':rec.get('l1Fee'),'operator_fee':rec.get('operatorFee'),'total_l2_l1_fee_wei':str(fee) if fee is not None else None,'weth_price_hour_timestamp':wts,'weth_price_hour_usd':wusd,'receipt_fee_usd_proxy':float(gas_usd) if gas_usd is not None else None,'historical_hourly_gross_usd_proxy':float(gross) if gross is not None else None,'historical_price_event_age_seconds':(h.get('loan_price_age_seconds') if h else None),'quote':qmeta,'quote_gross_usd_proxy':float(quote_gross) if quote_gross is not None else None,'quote_impact_usd_proxy':float(impact) if impact is not None else None,'quote_after_receipt_fee_usd_proxy':float(qnet) if qnet is not None else None,'batch_after_fee_estimate':None,'batch_net_status':'unknown; no full batch quote set was durably captured'})
    counts={'lt_100':1314,'100_1k':623,'1k_10k':333,'ge_10k':112}
    buckets={}
    for b in ('lt_100','100_1k','1k_10k','ge_10k'):
        rr=[x for x in rows if x['bucket']==b]
        def qcol(k,p): return _quantile([x[k] for x in rr],p)
        buckets[b]={'target_tx_n':len(rr),'receipt_fee_known_n':sum(x['total_l2_l1_fee_wei'] is not None for x in rr),'gross_historical_usd_known_n':sum(x['historical_hourly_gross_usd_proxy'] is not None for x in rr),'gross_historical_usd_unknown_n':sum(x['historical_hourly_gross_usd_proxy'] is None for x in rr),'receipt_fee_usd_median':qcol('receipt_fee_usd_proxy',.5),'receipt_fee_usd_p90':qcol('receipt_fee_usd_proxy',.9),'historical_gross_usd_median':qcol('historical_hourly_gross_usd_proxy',.5),'historical_gross_usd_p90':qcol('historical_hourly_gross_usd_proxy',.9),'gross_minus_actual_fee_usd_median_no_dex':_quantile([x['historical_hourly_gross_usd_proxy']-x['receipt_fee_usd_proxy'] for x in rr if x['historical_hourly_gross_usd_proxy'] is not None and x['receipt_fee_usd_proxy'] is not None],.5),'gross_minus_actual_fee_usd_p90_no_dex':_quantile([x['historical_hourly_gross_usd_proxy']-x['receipt_fee_usd_proxy'] for x in rr if x['historical_hourly_gross_usd_proxy'] is not None and x['receipt_fee_usd_proxy'] is not None],.9),'route_quote_known_n':sum(x['quote_after_receipt_fee_usd_proxy'] is not None for x in rr),'route_quote_unknown_n':sum(x['quote_after_receipt_fee_usd_proxy'] is None for x in rr),'route_net_median':qcol('quote_after_receipt_fee_usd_proxy',.5),'route_net_p90':qcol('quote_after_receipt_fee_usd_proxy',.9),'sample_current_usd_bucket_population_event_count':counts[b]}
    small=[x for x in rows if x['bucket'] in ('lt_100','100_1k')]
    # Reweight the two frozen bucket strata by 30d source event counts; this is only a sensitivity on sample observations.
    vals=[]
    for x in small:
        if x['historical_hourly_gross_usd_proxy'] is not None and x['receipt_fee_usd_proxy'] is not None:
            vals.append((x['historical_hourly_gross_usd_proxy']-x['receipt_fee_usd_proxy'],counts[x['bucket']]/20))
    vals.sort(key=lambda p:p[0]); total=sum(w for _,w in vals)
    def wq(p):
        if not vals:return None
        cutoff=total*p; accum=0
        for value,w in vals:
            accum+=w
            if accum>=cutoff:return value
        return vals[-1][0]
    summary={'schema_version':1,'manifest_sha256':__import__('hashlib').sha256((out_dir/'sample_manifest.json').read_bytes()).hexdigest(),'selected_tx_count':len(rows),'receipt_count':len(receipts),'receipt_targets_with_actual_l2_l1_fee':sum(x['total_l2_l1_fee_wei'] is not None for x in rows),'receipt_non_success':sum(x['receipt_status'] not in ('0x1','0x01') for x in rows),'quote_probe_saved_targets':len(quote_by),'quote_probe_transactions':quote_by,'buckets':buckets,'lt_1k_sample_reweighted_no_dex_fee_adjusted_gross_quantiles_sensitivity':{'priced_sample_n':len(vals),'unknown_sample_n':len(small)-len(vals),'weighted_median':wq(.5),'weighted_p90':wq(.9),'interpretation':'stratified distinct-tx sample weighted by R016 event counts; not a design-unbiased estimate and excludes unknown-price outcomes'},'limits':['Quotes for the 177/210 in-memory batch were not durably checkpointed before the conservative shared begin ceiling was reached; they are excluded.','No per-bucket DEX net conclusion: only the first saved representative quote probe is reproducible.','The target-only fee subtraction assigns the entire transaction fee to that event; batch net remains unknown without a complete same-block quote set for all events.','Hourly historical USD proxy and block-end Quoter state are not exact intra-transaction USD/quote; no N-1 quote was fetched.','No code evidence for source inventory, actual Morpho callback, capital requirement, or full liquidation caller PnL.','No finite best/worst route-net sensitivity can be inferred for 79 missing target quotes.']}
    out_dir.mkdir(parents=True,exist_ok=True); p=out_dir/'analysis_summary.json'; p.write_text(json.dumps({'summary':summary,'targets':rows},indent=2,ensure_ascii=False)+'\n')
    print('offline_summary targets=%d receipts=%d saved_quote_targets=%d'%(len(rows),len(receipts),len(quote_by)))
    print('bucket_summary='+json.dumps(buckets,sort_keys=True))
    print('analysis=%s sha256=%s'%(p,__import__('hashlib').sha256(p.read_bytes()).hexdigest()))
    return summary

if __name__ == '__main__':
    import sys
    if '--analyze' in sys.argv:
        analyze_offline()
    else:
        main()
