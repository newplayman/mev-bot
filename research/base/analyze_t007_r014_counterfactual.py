"""Offline predecessor-state/index audit for T-007 R014; never performs network I/O."""
from __future__ import annotations
import hashlib, json
from collections import Counter, defaultdict
from statistics import median
from pathlib import Path

EXT = Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-007')
R012 = EXT / 'OP-r012'
R014 = EXT / 'OP-r014'
OUT = EXT / 'OP-r014/offline_counterfactual_summary.json'

def norm(x): return str(x).lower()
def params(item):
    decoded = item.get('decoded') or {}
    return {p.get('name'): p.get('value') for p in decoded.get('parameters', [])}
def read_events():
    rows = {}
    for path in (R012/'raw-pages').glob('*.json'):
        obj = json.loads(path.read_text())
        for item in obj.get('body', {}).get('items', []):
            p = params(item)
            if not p.get('amountOut') or not p.get('amountIn'):
                continue
            pair = norm(item.get('address', {}).get('hash') or obj.get('address'))
            tx = norm(item.get('transaction_hash'))
            idx = int(item.get('index', '0'), 0) if isinstance(item.get('index'), str) else int(item.get('index', 0))
            key = (pair, tx, idx)
            row = {'pair':pair,'tx_hash':tx,'log_index':idx,'block':int(item['block_number']),
                  'timestamp':item.get('block_timestamp'),'block_hash':item.get('block_hash'),
                  'amountOut_raw':int(p['amountOut']),'amountIn_raw':int(p['amountIn']),
                  'sender':p.get('sender'),'receiver':p.get('receiver'),'raw_page':path.name}
            rows[key] = row
    return rows

def main():
    top = json.loads((R014/'top10_candidates.json').read_text())
    inv = json.loads((EXT/'token_pair_inventory.json').read_text())
    inv_by = {norm(x['pair']):x for x in inv['pairs']}
    all_events = read_events()
    selected_pairs = {norm(x['pair']):x for x in top['top10']}
    per_pair = []
    top_rows=[]
    for pair, meta in selected_pairs.items():
        events = sorted((r for r in all_events.values() if r['pair']==pair), key=lambda x:(x['block'],x['log_index'],x['tx_hash']))
        # Keep only frozen R014 window, sorted history pages can include boundary edges.
        start=top['window']['start_timestamp']; end=top['window']['end_timestamp_inclusive']
        inside=[r for r in events if r['timestamp'] and start <= int(__import__('datetime').datetime.fromisoformat(r['timestamp'].replace('Z','+00:00')).timestamp()) <= end]
        # Event's previous successful swap is only recoverable when an earlier captured event exists.
        for i,row in enumerate(inside):
            prev = next((e for e in reversed(events) if (e['block'],e['log_index']) < (row['block'],row['log_index'])), None)
            row['predecessor'] = prev
            top_rows.append(row)
        tx_counts=Counter(r['tx_hash'] for r in inside)
        state=next((s for s in json.loads((R012/'coverage_summary_r012.json').read_text())['pair_states'] if norm(s.get('address') or s.get('pair'))==pair),{})
        per_pair.append({'rank':meta['rank'],'pair':pair,'candidate_unique_txs':meta['window_unique_transactions'],
          'raw_event_count_in_window':len(inside),'distinct_tx_in_window':len(tx_counts),
          'multi_event_tx_count':sum(1 for n in tx_counts.values() if n>1),
          'events_in_multi_event_txs':sum(n for n in tx_counts.values() if n>1),
          'predecessor_recovered':sum(r['predecessor'] is not None for r in inside),
          'predecessor_missing':sum(r['predecessor'] is None for r in inside),
          'earliest_event_block':inside[0]['block'] if inside else None,
          'latest_event_block':inside[-1]['block'] if inside else None,
          'coverage_status':meta.get('coverage_status'),'inventory_period_seconds':inv_by.get(pair,{}).get('targetAuctionPeriod_seconds'),
          'period_provenance':'OP-r008-history/factory_paircreated_coverage.json; decoded uint64 from official PairCreated event second data word',
          'period_factory_pair_found':pair in {norm(x['pair']) for x in json.loads((Path("/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/OP-r008-history/factory_paircreated_coverage.json")).read_text())['pairs']}})
    sample = json.loads((R014/'stratified_two_per_pair.json').read_text())
    feequote = json.loads((R014/'receipt_quote_probe_raw.json').read_text())
    fullquote = json.loads((R014/'full_quote_probe_raw.json').read_text())
    factory = json.loads((Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/OP-r008-history/factory_paircreated_coverage.json')).read_text())
    factory_by = {norm(x['pair']):x for x in factory['pairs']}
    quote_by = {(norm(c['pair']),norm(c['tx_hash'])):c for c in fullquote.get('candidates',[])}
    rec_by = {norm(r['tx_hash']):r for r in feequote.get('receipts',[])}
    joins=[]
    for pairrec in sample['pairs']:
        pair=norm(pairrec['pair'])
        for sm in pairrec['additional_samples']:
            sel=sm['selected']; tx=norm(sel['tx_hash']); row=next((r for r in top_rows if r['pair']==pair and r['tx_hash']==tx and r['log_index']==int(sel['logIndex'])),None)
            q=quote_by.get((pair,tx)); receipt=rec_by.get(tx)
            joins.append({'rank':pairrec['rank'],'pair':pair,'tx_hash':tx,'block':sel['block'],'log_index':sel['logIndex'],
              'matched_frozen_event':row is not None,
              'predecessor_event':({'tx_hash':row['predecessor']['tx_hash'],'block':row['predecessor']['block'],'log_index':row['predecessor']['log_index'],'amountIn_raw':row['predecessor']['amountIn_raw'],'timestamp':row['predecessor']['timestamp']} if row and row['predecessor'] else None),
              'period_seconds_inventory_only':inv_by.get(pair,{}).get('targetAuctionPeriod_seconds'),
              'quote_candidate_present':q is not None,'quote_candidate':q,
              'receipt_present':receipt is not None,'receipt_request_id':receipt.get('meta',{}).get('request_id') if receipt else None,
              'receipt_provider':receipt.get('meta',{}).get('provider') if receipt else None,
              'strict_two_block_same_lot_cap_status':'unknown; no two-block historical cap evidence joined for this lot'})
    representative_joins=[]
    for q in fullquote.get('candidates',[]):
        pair=norm(q['pair']); tx=norm(q['tx_hash'])
        row=next((r for r in top_rows if r['pair']==pair and r['tx_hash']==tx),None)
        receipt=rec_by.get(tx)
        representative_joins.append({'rank':q.get('rank'),'pair':pair,'tx_hash':tx,'block':q.get('block'),
          'log_index':row['log_index'] if row else None,'event_amountOut_raw':row['amountOut_raw'] if row else None,
          'event_amountIn_raw_WETH':row['amountIn_raw'] if row else None,
          'prior_event':({'tx_hash':row['predecessor']['tx_hash'],'block':row['predecessor']['block'],'log_index':row['predecessor']['log_index'],'amountIn_raw':row['predecessor']['amountIn_raw'],'timestamp':row['predecessor']['timestamp']} if row and row['predecessor'] else None),
          'inventory_period_seconds':inv_by.get(pair,{}).get('targetAuctionPeriod_seconds'),
          'factory_period_raw_event_confirmed':pair in factory_by,
          'quote_amountOut_WETH_raw':(q.get('uniswap_v3',{}).get('quote') or {}).get('amountOut_WETH_raw'),
          'quote_at_block_end_not_execution_prestate':True,'receipt_present':receipt is not None,
          'receipt_request_id':receipt.get('meta',{}).get('request_id') if receipt else None,
          'receipt_provider':receipt.get('meta',{}).get('provider') if receipt else None,
          'strict_two_block_same_lot_cap_status':'unknown; quote/receipt do not prove historical source cap at two pre-fill blocks'})
    rank3_pair = norm('0x006e714accbfeecd561a9b590e919402e871a91d')
    rank3_rows = [r for r in top_rows if r['pair'] == rank3_pair]
    rank3_gross = [r['amountOut_raw'] - r['amountIn_raw'] for r in rank3_rows]
    hurdles = [100_000_000_000_000, 300_000_000_000_000, 1_000_000_000_000_000]
    rank3_sensitivity = {
      'pair':rank3_pair,'event_count':len(rank3_rows),'distinct_tx_count':len({r['tx_hash'] for r in rank3_rows}),
      'assumption':'Sensitivity only: assume all share amountOut redeems 1:1 to WETH throughout this window. Existing asset/previewRedeem observations show equality only at three sampled blocks, not across the entire window.',
      'preview_evidence':[
        {'sample':'start','block':156657537,'asset':'WETH','amountOut_raw':1385220150362808,'previewRedeem_raw':1385220150362808,'request_ids':['c9d8225f281d4af79e1779363ff31bc3','b82b67a8bed1481da556df9ee977c54d']},
        {'sample':'midpoint-size','block':157295036,'asset':'WETH','amountOut_raw':1346060730196688,'previewRedeem_raw':1346060730196688,'request_ids':['87101845f51345ceabca42ffc757ff11','6b5850991a6341e7b19aa12b98412cab']},
        {'sample':'end representative','block':157942585,'asset':'WETH','amountOut_raw':1404888113715568,'previewRedeem_raw':1404888113715568,'request_ids':['a3e6ee9aca12499285902c57eb9bab2c','0c475b0dea7e479ebdb4c25e930297f5']}
      ],
      'conditional_gross_raw_WETH':{'median':median(rank3_gross),'max':max(rank3_gross),'min':min(rank3_gross)},
      'hurdles':[{'X_raw_WETH':x,'X_WETH':x/10**18,'count_gross_ge_X':sum(v>=x for v in rank3_gross),'max_gross_minus_X_raw':max(rank3_gross)-x,'median_gross_minus_X_raw':median(rank3_gross)-x} for x in hurdles],
      'whole_window_redeem_rate':'unknown; do not extrapolate the sampled 1:1 preview values',
      'local_official_source_or_verified_abi':'not found in the T-007 worktree or existing T-007 data; ERC-4626 ABI calls do not establish an invariant 1:1 redeem rate'}
    tx_events=defaultdict(list)
    for r in top_rows: tx_events[r['tx_hash']].append(r)
    result={'source_files':{'top10_candidates':str(R014/'top10_candidates.json'),'raw_pages':str(R012/'raw-pages'),'period_inventory':str(EXT/'token_pair_inventory.json'),'factory_paircreated_period_evidence':str(Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-003b/OP-r008-history/factory_paircreated_coverage.json')),'stratified_samples':str(R014/'stratified_two_per_pair.json'),'full_quotes':str(R014/'full_quote_probe_raw.json'),'receipts':str(R014/'receipt_quote_probe_raw.json')},
      'top10_candidate_unique_tx_sum':sum(x['window_unique_transactions'] for x in top['top10']),
      'top10_raw_event_count':len(top_rows),'top10_distinct_tx_count':len(tx_events),
      'same_tx_multiple_top10_events':sum(1 for es in tx_events.values() if len(es)>1),
      'multi_event_tx_event_count':sum(len(es) for es in tx_events.values() if len(es)>1),
      'top10_predecessor_recovered_event_count':sum(x['predecessor'] is not None for x in top_rows),
      'top10_predecessor_missing_event_count':sum(x['predecessor'] is None for x in top_rows),
      'rank3_conditional_gross_sensitivity':rank3_sensitivity,
      'median_below_1e-4WETH_evidence_cost':{'population_n':931,'minimum_strict_observations_below_threshold':466,'fraction':466/931,'meaning':'For a complete 931-row population, at least 466 gross values must be strictly below 1e-4 WETH to establish median < 1e-4 WETH. This is a measurement requirement, not a result for the top10 population.'},
      'strict_two_block_same_lot_cap_proven_count':0,'strict_status':'unknown for all sampled candidate rows: available data do not jointly establish same-lot cap at two pre-fill blocks.',
      'tpda_counterfactual_formula':'V_WETH(lot at valuation block) - fee_WETH - X; required input budget B=V-fee-X. For known pair period T and previous successful event (A,L), first integer second P(t)<=B is A+floor(T*L/(B+1))+1 for B>=100. This is conditional fixed-lot math, not proof source balance/cap or execution availability.',
      'per_pair':per_pair,'stratified_sample_joins':joins,'representative_quote_receipt_joins':representative_joins}
    OUT.write_text(json.dumps(result,indent=2))
    print(json.dumps({k:v for k,v in result.items() if k not in ('per_pair','stratified_sample_joins')},indent=2))
    print('per_pair',json.dumps(per_pair,indent=2))
    print('additional_stratified_join_count',len(joins),'matched_event_rows',sum(x['matched_frozen_event'] for x in joins),'quote_rows_in_these_20',sum(x['quote_candidate_present'] for x in joins),'receipt_rows_in_these_20',sum(x['receipt_present'] for x in joins))
    print('representative_quote_join_count',len(representative_joins),'matched_event_rows',sum(x['prior_event'] is not None for x in representative_joins),'receipt_rows',sum(x['receipt_present'] for x in representative_joins))
    print('rank3_conditional_gross',json.dumps(rank3_sensitivity,sort_keys=True))
if __name__=='__main__': main()
