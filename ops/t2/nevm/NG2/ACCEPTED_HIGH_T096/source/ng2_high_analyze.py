#!/usr/bin/env python3
"""Rebuild NAVI mark-to-market economics from frozen NF events + NG2 high raw."""
import csv, datetime as dt, hashlib, json, pathlib, statistics
from collections import Counter, defaultdict
from decimal import Decimal
from ng2_navi_analyze import parse_events, load_types, NF, START, END

HIGH=pathlib.Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/ng2/20261011T101816Z/high')
OUT=pathlib.Path('ops/t2/nevm/NG2')
D=Decimal

def read_manifest():
    rows=[]
    p=HIGH/'raw_manifest.jsonl'
    with p.open() as f:
        for line in f:
            r=json.loads(line); b=(HIGH/r['response_file']).read_bytes()
            assert hashlib.sha256(b).hexdigest()==r['response_sha256']
            r['_body']=b; rows.append(r)
    return rows

def views(rows):
    meta={}; prices={}; tx={}
    for r in rows:
        if r['error'] or not r['_body']: continue
        parsed=json.loads(r['_body'])
        data=(parsed if r['source']=='price' else parsed.get('data')) or {}
        if r['source']=='sui':
            for k,v in data.items():
                if k.startswith('m') and v and 'decimals' in v: meta[int(k[1:])]=int(v['decimals'])
                if k.startswith('t') and v and v.get('digest'):
                    old=tx.get(v['digest'],{})
                    merged=old|v
                    if old.get('effects') or v.get('effects'): merged['effects']=(old.get('effects') or {})|(v.get('effects') or {})
                    if old.get('gasInput') or v.get('gasInput'): merged['gasInput']=(old.get('gasInput') or {})|(v.get('gasInput') or {})
                    if old.get('transactionJson') or v.get('transactionJson'): merged['transactionJson']=v.get('transactionJson') or old.get('transactionJson')
                    tx[v['digest']]=merged
        elif r['source']=='price':
            for key,v in (data.get('coins') or {}).items():
                if v and v.get('price') is not None: prices[(key.lower(),r['url'].split('/historical/')[1].split('/')[0])]=v
    types=load_types()
    return meta,prices,tx,types

def build():
    manifest=read_manifest(); meta,prices,tx,types=views(manifest); events=parse_events()
    # CoinMetadata response aliases are m0..m15 local to each batch. Recover by matching
    # aliases from request body rather than assuming global asset IDs.
    meta_by_type={}
    for r in manifest:
        if r['source']!='sui' or r['error']: continue
        req=r.get('request') or {}
        q=req.get('query','')
        if 'coinMetadata' not in q: continue
        data=json.loads(r['_body']).get('data') or {}
        import re
        for m in re.finditer(r'm(\d+): coinMetadata\(coinType:"([^"]+)"\)',q):
            v=data.get('m'+m.group(1));
            if v and v.get('decimals') is not None: meta_by_type[m.group(2).lower()]=int(v['decimals'])
    for aid,ct in types.items():
        if aid not in meta:
            key=(ct if ct.startswith('0x') else '0x'+ct).lower()
            if key in meta_by_type: meta[aid]=meta_by_type[key]
    sample_reg=HIGH/'sample_register.json'; sample_items=json.loads(sample_reg.read_text())['sampled_transactions'] if sample_reg.exists() else []
    sample_digest_set={x['digest'] for x in sample_items}
    event_time_by_digest={e['transaction']['digest']:e['timestamp'] for e in events}
    sample_time_by_digest={x['digest']:int(dt.datetime.fromisoformat(event_time_by_digest[x['digest']].replace('Z','+00:00')).timestamp()) for x in sample_items if x['digest'] in event_time_by_digest}
    rows=[]; txevents=defaultdict(list); gas_emitted=set(); unpriced_pairs=Counter()
    for e in events:
        c=e['contents']['json']; ts=dt.datetime.fromisoformat(e['timestamp'].replace('Z','+00:00')); day=(ts.date()-START.date()).days
        ca=int(c['collateral_asset']); da=int(c['debt_asset']); digest=e['transaction']['digest']; tr=tx.get(digest)
        ca_type=types.get(ca,''); da_type=types.get(da,'')
        ca_key=('sui:'+((ca_type if ca_type.startswith('0x') else '0x'+ca_type))).lower(); da_key=('sui:'+((da_type if da_type.startswith('0x') else '0x'+da_type))).lower()
        daily_stamp=int((START+dt.timedelta(days=day,hours=12)).timestamp())
        exact_stamp=int(ts.timestamp()) if digest in sample_digest_set else None
        cp=prices.get((ca_key,str(exact_stamp))) if exact_stamp is not None else None
        dp=prices.get((da_key,str(exact_stamp))) if exact_stamp is not None else None
        exact_both=cp is not None and dp is not None
        cp=cp or prices.get((ca_key,str(daily_stamp))); dp=dp or prices.get((da_key,str(daily_stamp)))
        decimals_c=meta.get(ca); decimals_d=meta.get(da)
        gross=None; reason=''
        if decimals_c is None or decimals_d is None: reason='coinType decimals unavailable from chain metadata / verified source'
        elif cp is None or dp is None: reason='historical price missing for one/both coinTypes'
        else:
            collateral=D(c['collateral_amount'])-D(c['treasury']); debt=D(c['debt_amount'])
            gross=collateral/(D(10)**decimals_c)*D(str(cp['price']))-debt/(D(10)**decimals_d)*D(str(dp['price']))
        gas=None; gasusd=None; owner='UNKNOWN'; sender=(tr or {}).get('sender',{}).get('address','UNKNOWN'); status='UNKNOWN'
        if tr and tr.get('effects') and digest not in gas_emitted:
            ef=tr['effects']; summary=((ef.get('gasEffects') or {}).get('gasSummary') or {})
            if all(summary.get(k) is not None for k in ('computationCost','storageCost','storageRebate')):
                gas=D(str(int(summary['computationCost'])+int(summary['storageCost'])-int(summary['storageRebate'])))/D(10**9)
                sui_key='sui:0x2::sui::sui'; sp=(prices.get((sui_key,str(exact_stamp))) if exact_stamp is not None else None) or prices.get((sui_key,str(daily_stamp)))
                if sp: gasusd=gas*D(str(sp['price']))
            owner=((tr.get('gasInput') or {}).get('gasSponsor') or {}).get('address',sender); status=ef.get('status','UNKNOWN')
            gas_emitted.add(digest)
        elif digest in gas_emitted:
            owner='ALLOCATED_ON_FIRST_EVENT_ROW'
        row={'timestamp_utc':e['timestamp'],'date_utc':(START+dt.timedelta(days=day)).date().isoformat(),'digest':digest,'event_sequence':e['sequenceNumber'],'actor':c.get('sender'),'collateral_asset_id':ca,'collateral_coin_type':ca_type or 'UNKNOWN','collateral_decimals':decimals_c if decimals_c is not None else 'UNKNOWN','collateral_amount_raw_including_treasury':c['collateral_amount'],'treasury_raw':c['treasury'],'executor_collateral_raw':str(int(c['collateral_amount'])-int(c['treasury'])),'debt_asset_id':da,'debt_coin_type':da_type or 'UNKNOWN','debt_decimals':decimals_d if decimals_d is not None else 'UNKNOWN','debt_amount_raw':c['debt_amount'],'mark_price_basis':'exact transaction-time sample' if exact_both else 'daily fallback','collateral_price_usd':cp.get('price') if cp else 'UNKNOWN','collateral_price_timestamp':cp.get('timestamp') if cp else 'UNKNOWN','collateral_price_delta_seconds':abs(ts.timestamp()-int(cp['timestamp'])) if cp else 'UNKNOWN','debt_price_usd':dp.get('price') if dp else 'UNKNOWN','debt_price_timestamp':dp.get('timestamp') if dp else 'UNKNOWN','debt_price_delta_seconds':abs(ts.timestamp()-int(dp['timestamp'])) if dp else 'UNKNOWN','gross_mark_to_market_usd':str(gross) if gross is not None else 'UNKNOWN','gross_unknown_reason':reason,'tx_gas_sui':str(gas) if gas is not None else ('ALLOCATED_ON_FIRST_EVENT_ROW' if digest in gas_emitted else 'UNKNOWN'),'gas_usd':str(gasusd) if gasusd is not None else ('ALLOCATED_ON_FIRST_EVENT_ROW' if digest in gas_emitted else 'UNKNOWN'),'gas_owner':owner,'tx_sender':sender,'effects_status':status}
        rows.append(row); txevents[digest].append(row)
        if gross is None: unpriced_pairs[f'{ca}:{ca_type}|{da}:{da_type}']+=1
    # Fees are assigned once to tx, never repeated per event. For bucket totals reward stays event based.
    txrows=[]
    for digest,ers in txevents.items():
        known=[D(x['gross_mark_to_market_usd']) for x in ers if x['gross_mark_to_market_usd']!='UNKNOWN']
        gross=sum(known,D(0)) if len(known)==len(ers) else None
        tr=tx.get(digest); ef=(tr or {}).get('effects') or {}; summary=((ef.get('gasEffects') or {}).get('gasSummary') or {})
        gas=D(str(int(summary['computationCost'])+int(summary['storageCost'])-int(summary['storageRebate'])))/D(10**9) if all(summary.get(k) is not None for k in ('computationCost','storageCost','storageRebate')) else None
        day=ers[0]['date_utc']; day_idx=(dt.date.fromisoformat(day)-START.date()).days; daily_stamp=int((START+dt.timedelta(days=day_idx,hours=12)).timestamp()); stamp=sample_time_by_digest.get(digest,daily_stamp); sp=prices.get(('sui:0x2::sui::sui',str(stamp))) or prices.get(('sui:0x2::sui::sui',str(daily_stamp)))
        gasusd=gas*D(str(sp['price'])) if gas is not None and sp else None
        actor=ers[0]['actor']; gas_owner=((tr or {}).get('gasInput') or {}).get('gasSponsor',{}).get('address','UNKNOWN') if tr else 'UNKNOWN'; tx_sender=((tr or {}).get('sender') or {}).get('address','UNKNOWN') if tr else 'UNKNOWN'
        actor_gasusd=gasusd if gasusd is not None and gas_owner.lower()==actor.lower() else (D(0) if gasusd is not None and gas_owner!='UNKNOWN' else None)
        net=gross-actor_gasusd if gross is not None and actor_gasusd is not None else None
        txrows.append({'digest':digest,'date_utc':day,'actor':actor,'transaction_sender':tx_sender,'event_count':len(ers),'gross_mark_to_market_usd':str(gross) if gross is not None else 'UNKNOWN','gas_sui':str(gas) if gas is not None else 'UNKNOWN','gas_usd_total_tx_cost':str(gasusd) if gasusd is not None else 'UNKNOWN','actor_borne_gas_usd':str(actor_gasusd) if actor_gasusd is not None else 'UNKNOWN','known_net_usd':str(net) if net is not None else 'UNKNOWN','gross_coverage_events':f'{len(known)}/{len(ers)}','gas_owner':gas_owner,'gas_owner_is_actor':gas_owner.lower()==actor.lower() if gas_owner!='UNKNOWN' else 'UNKNOWN'})
    dayrows=[]; dayg=[]; daynet=[]; daycov=[]
    for i in range(30):
        date=(START+dt.timedelta(days=i)).date().isoformat(); ev=[r for r in rows if r['date_utc']==date]; g=[D(r['gross_mark_to_market_usd']) for r in ev if r['gross_mark_to_market_usd']!='UNKNOWN']; t=[x for x in txrows if x['date_utc']==date]; n=[D(x['known_net_usd']) for x in t if x['known_net_usd']!='UNKNOWN']
        complete=len(g)==len(ev); dayg.append(sum(g,D(0)) if complete else None); daynet.append(sum(n,D(0)) if len(n)==len(t) else None); daycov.append(len(g))
        dayrows.append({'period_start_utc':(START+dt.timedelta(days=i)).isoformat().replace('+00:00','Z'),'period_end_exclusive_utc':(START+dt.timedelta(days=i+1)).isoformat().replace('+00:00','Z'),'event_count':len(ev),'unique_tx_count':len(t),'gross_mark_to_market_usd':str(dayg[-1]) if dayg[-1] is not None else 'UNKNOWN','priced_event_partial_subtotal_usd':str(sum(g,D(0))),'known_net_usd':str(daynet[-1]) if daynet[-1] is not None else 'UNKNOWN','priced_event_coverage':f'{len(g)}/{len(ev)}','unpriced_events':len(ev)-len(g),'gas_covered_tx':f'{sum(x["gas_usd_total_tx_cost"]!="UNKNOWN" for x in t)}/{len(t)}'})
    # Metrics only use fully priced event totals; any missing valuation forces UNKNOWN.
    full=sum(x is not None for x in dayg); totals=[x for x in dayg if x is not None]
    gross_total=sum(totals,D(0)) if full==30 else None
    median= D(str(statistics.median(totals))) if full==30 else None
    peak=max(totals) if full==30 and totals else None
    burst=peak/median if peak is not None and median is not None and median!=0 else None
    actorvals=defaultdict(list)
    for r in rows:
        if r['gross_mark_to_market_usd']!='UNKNOWN': actorvals[r['actor']].append(D(r['gross_mark_to_market_usd']))
    buckets={k:{'events':0,'amount_usd':'0','unique_actors':0,'top1_actor':None,'top1_share':None} for k in ('<1','1-10','10-100','>=100')}; bactors=defaultdict(Counter)
    for r in rows:
        if r['gross_mark_to_market_usd']=='UNKNOWN': continue
        v=D(r['gross_mark_to_market_usd']); k='<1' if v<D(1) else '1-10' if v<D(10) else '10-100' if v<D(100) else '>=100'; buckets[k]['events']+=1; buckets[k]['amount_usd']=str(D(buckets[k]['amount_usd'])+v); bactors[k][r['actor']]+=1
    for k in buckets:
        buckets[k]['unique_actors']=len(bactors[k]); total=sum(bactors[k].values()); top=bactors[k].most_common(1)
        buckets[k]['top1_actor']=top[0][0] if top else None; buckets[k]['top1_share']=top[0][1]/total if top and total else None
    sample_reg=HIGH/'sample_register.json'; sample_items=json.loads(sample_reg.read_text())['sampled_transactions'] if sample_reg.exists() else []
    sample_records=[]
    for r in manifest:
        if r['source']!='sui' or r['error']: continue
        payload=r.get('request') or {}; q=payload.get('query','')
        if 'transactionJson' not in q: continue
        for alias,t in (json.loads(r['_body']).get('data') or {}).items():
            if t and t.get('digest'): sample_records.append(t)
    sample_by_digest={x['digest']:x for x in sample_records}; sample_evidence=[]
    for x in sample_items:
        t=sample_by_digest.get(x['digest']);
        if not t: continue
        tj=t.get('transactionJson') or {}; ptb=((tj.get('kind') or {}).get('programmableTransaction') or {}); calls=[]
        for command in ptb.get('commands',[]):
            call=command.get('moveCall')
            if call: calls.append({k:call.get(k) for k in ('package','module','function','arguments')})
        effects=t.get('effects') or {}; changes=effects.get('balanceChangesJson') or []; actor=(t.get('sender') or {}).get('address'); owner=((t.get('gasInput') or {}).get('gasSponsor') or {}).get('address')
        sample_evidence.append({'digest':x['digest'],'selection_stratum':x['stratum'],'actor':actor,'gas_owner':owner or actor,'effects_timestamp':effects.get('timestamp'),'effects_status':effects.get('status'),'gas_summary':((effects.get('gasEffects') or {}).get('gasSummary') or {}),'actor_balance_changes':[v for v in changes if (v.get('address') or '').lower()==(actor or '').lower()],'all_balance_changes':changes,'ptb_inputs':ptb.get('inputs',[]),'move_calls':calls,'oracle_update_calls':[v for v in calls if v.get('module')=='oracle_pro' or 'oracle' in (v.get('function') or '').lower()],'flash_calls':[v for v in calls if any(s in (v.get('function') or '').lower() for s in ('flash','borrow_flashloan'))],'flash_amount_fee_decode':'UNKNOWN: PTB call/input evidence saved, but borrow/repay values and flash fee are not decoded or proven free'})
    oracle_txs=sum(bool(x['oracle_update_calls']) for x in sample_evidence); flash_txs=sum(bool(x['flash_calls']) for x in sample_evidence)
    (OUT/'navi_sample_evidence.json').write_text(json.dumps({'selection_rule':json.loads(sample_reg.read_text()).get('selection_rule') if sample_reg.exists() else 'UNKNOWN','sampled_unique_transactions':len(sample_evidence),'oracle_update_tx_count':oracle_txs,'flash_call_tx_count':flash_txs,'population_inference':'not supported by this selected sample','traces':sample_evidence},indent=2,ensure_ascii=False)+'\n')
    unknown_asset_events=[]; unknown_asset_ids=Counter(); unknown_actor_balance_types=defaultdict(Counter)
    for e in events:
        c=e['contents']['json']; aids=[int(c[k]) for k in ('collateral_asset','debt_asset') if int(c[k]) not in types]
        if not aids: continue
        digest=e['transaction']['digest']; tr=tx.get(digest) or {}; changes=((tr.get('effects') or {}).get('balanceChangesJson') or []); actor=(c.get('sender') or '').lower()
        actor_changes=[v for v in changes if (v.get('address') or '').lower()==actor]
        for aid in aids: unknown_asset_ids[aid]+=1; unknown_actor_balance_types[aid].update(v.get('coinType','UNKNOWN') for v in actor_changes)
        unknown_asset_events.append({'digest':digest,'timestamp_utc':e['timestamp'],'collateral_asset_id':int(c['collateral_asset']),'debt_asset_id':int(c['debt_asset']),'actor':c.get('sender'),'actor_balance_changes':actor_changes})
    unknown_reconciliation={'unmapped_asset_ids':{str(k):{'event_leg_count':v,'actor_balance_change_coin_types':dict(unknown_actor_balance_types[k])} for k,v in unknown_asset_ids.items()},'unmapped_event_count':len(unknown_asset_events),'unmapped_unique_tx_count':len({x['digest'] for x in unknown_asset_events}),'mapping_conclusion':'UNKNOWN: frozen NAVI SDK config has IDs 0..31; 24 event legs use IDs 32..34. For those transaction senders, balanceChangesJson contained only SUI net deltas and did not independently identify the event coinType. No inferred mapping used.','events':unknown_asset_events}
    (OUT/'navi_unknown_asset_reconciliation.json').write_text(json.dumps(unknown_reconciliation,indent=2,ensure_ascii=False)+'\n')
    known=[x for x in txrows if x['known_net_usd']!='UNKNOWN']
    trim_sorted=sorted(known,key=lambda x:D(x['known_net_usd']),reverse=True); trimmed=trim_sorted[3:]
    trimmed_daily=(sum((D(x['known_net_usd']) for x in trimmed),D(0))/D(30)) if len(known)==len(txrows) else None
    shares={};
    for s in (D('0.05'),D('0.10')):
        reach=trimmed_daily*s if trimmed_daily is not None else None
        shares[str(s)]={'daily_reachable_usd':str(reach) if reach is not None else 'UNKNOWN','gap_to_50_usd':str(max(D(0),D(50)-reach)) if reach is not None else 'UNKNOWN','required_multiple':str(D(50)/reach) if reach is not None and reach>0 else ('DEGENERATE' if reach==0 else 'UNKNOWN'),'decision':'FORWARD_CANDIDATE' if reach is not None and reach>=50 else ('NOT_CANDIDATE' if reach is not None else 'DATA_INCOMPLETE')}
    write_csv(OUT/'navi_liquidations.csv',rows); write_csv(OUT/'navi_transactions.csv',txrows); write_csv(OUT/'navi_daily.csv',dayrows)
    partial=sum((D(r['gross_mark_to_market_usd']) for r in rows if r['gross_mark_to_market_usd']!='UNKNOWN'),D(0))
    max_delta=max([float(r[k]) for r in rows for k in ('collateral_price_delta_seconds','debt_price_delta_seconds') if r[k]!='UNKNOWN'],default=None)
    median_delta=statistics.median([float(r[k]) for r in rows for k in ('collateral_price_delta_seconds','debt_price_delta_seconds') if r[k]!='UNKNOWN']) if any(r[k]!='UNKNOWN' for r in rows for k in ('collateral_price_delta_seconds','debt_price_delta_seconds')) else None
    valid_examples=[]
    for predicate in (lambda r:'coinMetadata' in (r.get('request') or {}).get('query',''),lambda r:'transaction(digest' in (r.get('request') or {}).get('query',''),lambda r:r['source']=='price'):
        match=next((r for r in manifest if predicate(r) and not r['error'] and r['response_bytes']>0 and not (json.loads(r['_body']).get('errors') or json.loads(r['_body']).get('error'))),None)
        if match: valid_examples.append({'seq':match['seq'],'request_sha256':match['request_sha256'],'sha256':match['response_sha256'],'bytes':match['response_bytes'],'source':match['source'],'http_status':match['http_status']})
    gas_sui_vals=[D(x['gas_sui']) for x in txrows if x['gas_sui']!='UNKNOWN']; gas_owner_diff=sum(x['gas_owner_is_actor'] is False for x in txrows)
    res={'protocol':'NAVI','window':'[2026-09-11T09:42:25Z,2026-10-11T09:42:25Z)','source_commit':'327403e2d27a5b0983619a6c29a090a57a9adddc','events':len(rows),'unique_transactions':len(txrows),'actors':len({r['actor'] for r in rows}),'gross_mark_to_market_usd_total':str(gross_total) if gross_total is not None else 'UNKNOWN','gross_priced_event_partial_subtotal_usd':str(partial),'unpriced_asset_pair_events':dict(unpriced_pairs),'daily_gross_median_usd':str(median) if median is not None else ('DEGENERATE' if full==30 and median==0 else 'UNKNOWN'),'peak_daily_gross_usd':str(peak) if peak is not None else 'UNKNOWN','peak_date':dayrows[dayg.index(peak)]['period_start_utc'][:10] if peak is not None else 'UNKNOWN','burst_multiple_peak_over_median':str(burst) if burst is not None else ('DEGENERATE' if median==0 else 'UNKNOWN'),'priced_events':sum(daycov),'priced_event_coverage':f'{sum(daycov)}/{len(rows)}','daily_price_event_timestamp_delta_seconds_median':median_delta,'daily_price_event_timestamp_delta_seconds_max':max_delta,'gas_covered_transactions':sum(x['gas_sui']!='UNKNOWN' for x in txrows),'gas_coverage':f'{sum(x["gas_sui"]!="UNKNOWN" for x in txrows)}/{len(txrows)}','gas_usd_covered_transactions':sum(x['gas_usd_total_tx_cost']!='UNKNOWN' for x in txrows),'gas_owner_differs_from_actor_transactions':gas_owner_diff,'gas_sui_min':str(min(gas_sui_vals)) if gas_sui_vals else 'UNKNOWN','gas_sui_median':str(D(str(statistics.median(gas_sui_vals)))) if gas_sui_vals else 'UNKNOWN','gas_sui_max':str(max(gas_sui_vals)) if gas_sui_vals else 'UNKNOWN','mark_to_market_difference_buckets':buckets,'bucket_top1_metric':'top1 actor share of events in bucket, not dollar amount','daily_coverage':dayrows,'trim_rule':'unique transaction unit; sorted descending by actor-borne known_net_usd; remove largest three transactions; missing net in any transaction => trimmed daily UNKNOWN','trimmed_known_net_daily_usd':str(trimmed_daily) if trimmed_daily is not None else 'UNKNOWN','decision':'DATA_INCOMPLETE' if trimmed_daily is None else ('FORWARD_CANDIDATE' if any(D(v['daily_reachable_usd'])>=D(50) for v in shares.values()) else 'NOT_CANDIDATE'),'share_sensitivity':shares,'sample_evidence':{'transactions':len(sample_evidence),'oracle_update_txs':oracle_txs,'flash_call_txs':flash_txs,'population_inference':'not supported'},'unknown_asset_reconciliation':unknown_reconciliation,'price_method':'DefiLlama historical API sampled once per UTC day at the 12-hour offset from window-start anchor; actual returned timestamp preserved per collateral/debt side; exact tx-time price marks are separately available for registered 40-tx sample','gross_definition':'executor collateral=(collateral_amount-treasury); mark-to-market difference=executor collateral USD minus debt_amount USD, each side with its own coinType decimals and historical USD price. Proxy for emitted amount difference, not realized swap PnL.','unknown_costs':['flashloan fees','unobserved failed transaction gas','DEX slippage/fees','infrastructure costs'],'first_liquidatable_delay':'UNKNOWN: historical account threshold reconstruction absent; sample effects timestamp is not first-liquidatable timestamp','raw_manifest_sha256':hashlib.sha256((HIGH/'raw_manifest.jsonl').read_bytes()).hexdigest(),'raw_request_count':len(manifest),'raw_response_sha_examples':valid_examples,'asset_decimals':{str(k):v for k,v in sorted(meta.items())},'asset_coin_types':{str(k):v for k,v in sorted(types.items())}}
    (OUT/'RESULT.json').write_text(json.dumps(res,indent=2,ensure_ascii=False)+'\n')
    print(json.dumps({k:res[k] for k in ('events','unique_transactions','priced_event_coverage','gas_coverage','gross_mark_to_market_usd_total','trimmed_known_net_daily_usd','share_sensitivity')},indent=2))

def write_csv(path,rows):
    with path.open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]) if rows else ['status'],lineterminator='\n');w.writeheader();w.writerows(rows)

if __name__=='__main__': build()
