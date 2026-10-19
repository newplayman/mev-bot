import json, statistics, collections
ev=json.load(open('../rh_incremental_20261017/evidence.json'))
rows=ev['B_historical_fee_scenarios']['rows']
led=[]
for r in rows:
    s=r['source']
    led.append({'case_id':s['transaction_hash']+':'+s['event_id'].split(':')[-1],'date_utc':s['date_utc'],'block':s['block'],'borrower':s['borrower'],'repaid_assets_raw':s['repaid_assets_raw'],'seized_assets_raw':s['seized_assets_raw'],
      'business_surplus_raw':r['business_surplus_raw'],'est_exec_fee_usdg_raw':r['usdg_fee_estimate_raw'],'est_surplus_after_fee_raw':r['estimated_surplus_after_execution_fee_raw'],'gas_total_est':r['gas_total'],
      'evidence_level':'COUNTERFACTUAL_FORK_AND_NITRO_ESTIMATE (winner historical event; not our profit)','own_arrival_proven':False,'own_actual_profit':None})
# dedupe: same-block multi-borrower and repeated borrower flags
cnt=collections.Counter(l['borrower'] for l in led); blk=collections.Counter(l['block'] for l in led)
for l in led:
    l['borrower_event_count_in_sample']=cnt[l['borrower']]; l['same_block_cases']=blk[l['block']]
with open('ledger_B_historical_cases.jsonl','w') as f:
    for l in sorted(led,key=lambda x:(x['block'],x['borrower'])): f.write(json.dumps(l)+'\n')
def stats(sel,name):
    v=[l['est_surplus_after_fee_raw'] for l in sel]
    if not v: print(name,'n=0'); return {'n':0}
    srt=sorted(v,reverse=True)
    d={'name':name,'n':len(v),'distinct_borrowers':len({l['borrower'] for l in sel}),'sum_after_fee_usdg':sum(v)/1e6,'median_usdg':statistics.median(v)/1e6,'max_usdg':max(v)/1e6,'top1_share':srt[0]/sum(v) if sum(v)>0 else None,
       'sum_ex_top1_usdg':(sum(v)-srt[0])/1e6,'nonpositive':sum(1 for x in v if x<=0)}
    print(d); return d
S={}
S['codex_window_10_09_to_10_15']=stats([l for l in led if '2026-10-09'<=l['date_utc']<='2026-10-15'],'codex 7d window 10/09-10/15')
S['t1r_window_10_12_to_10_18']=stats([l for l in led if '2026-10-12'<=l['date_utc']<='2026-10-18'],'T1R 7d window 10/12-10/18')
S['burst_10_10_to_10_11']=stats([l for l in led if l['date_utc'] in('2026-10-10','2026-10-11')],'burst 10/10-10/11')
S['non_burst_all']=stats([l for l in led if l['date_utc'] not in('2026-10-10','2026-10-11')],'non-burst (10/8,10/9,10/14)')
S['all_38']=stats(led,'all 38')
S['one_per_borrower_max']=None
# one best case per borrower (independent-resource view)
best={}
for l in led:
    b=l['borrower']
    if b not in best or l['est_surplus_after_fee_raw']>best[b]['est_surplus_after_fee_raw']: best[b]=l
S['one_per_borrower_max']=stats(list(best.values()),'max case per borrower (18)')
json.dump(S,open('B_regime_stats.json','w'),indent=1)
# A ledger
A=json.load(open('A_releases.json'))['releases']; M={m['block']:m for m in json.load(open('A_margin_v4funded.json'))}
with open('ledger_A_releases.jsonl','w') as f:
    for r in A:
        m=M.get(r['block'])
        f.write(json.dumps({'tx':r['tx'],'block':r['block'],'tx_index':r['tx_index'],'nonce':r['nonce'],'executor':r['to'],'sender':r['from'],'uni_paid_raw':r['uni_paid_raw'],'n_assets':r['n_assets'],
          'gas_fee_eth':r['fee_wei']/1e18,'observed_proceeds_eth':m['proceeds_eth'] if m else None,'uni_cost_eth_at_v4_spot':m['spot_cost_eth'] if m else None,
          'v4_funded_buy_cost_eth_incl_1pct_fee_and_impact':m['v4_buy_cost_eth_incl_fee_impact'] if m else None,'margin_if_v4_funded_eth':m['margin_v4_funded'] if m else None,
          'evidence_level':'ONCHAIN_HISTORICAL_WINNER_FLOW (not our profit)'})+'\n')
# E ledger
Fs=json.load(open('fills_sample.json'))
with open('ledger_E_fills_sample.jsonl','w') as f:
    for x in Fs: f.write(json.dumps(x)+'\n')
print('ok')
