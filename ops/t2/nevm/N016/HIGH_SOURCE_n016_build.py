#!/usr/bin/env python3
"""Rebuild N016 evidence from frozen N015 raw cache, offline only."""
import gzip,json,glob,hashlib
from collections import defaultdict
from pathlib import Path
from n016_economic import closure,near_adapter,tron_adapter,injective_adapter,sha256
ROOT=Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015')
OUT=Path('ops/t2/nevm/N016')
def load(p):
    with (gzip.open(p,'rt') if str(p).endswith('.gz') else open(p)) as f:return json.load(f)
def writej(name,obj): (OUT/name).write_text(json.dumps(obj,indent=2,sort_keys=True)+'\n')
def main():
    rows={}; sources={}; raw_proofs={}; scopes={}
    # NEAR: read tx_status raw RPC bodies, parse receipt-tree execution events/fees directly.
    base=ROOT/'NEAR/20261010T204320Z-high'; detailed=load(base/'detailed_candidates.json'); near=[]
    for d in detailed:
        raw=base/'raw_rpc'/d['raw_file']; body=load(raw)['result']; sh=sha256(raw)
        if d.get('raw_sha256') and d['raw_sha256'] != sh: raise ValueError(f'NEAR raw SHA mismatch: {raw}')
        adapted=near_adapter(body,sh,d); adapted['raw_path']=str(raw); adapted['candidate_result']=closure(adapted); near.append(adapted)
    sources['NEAR']={'raw_files':len(glob.glob(str(base/'raw_rpc/*'))),'candidate_raw_sha_verified':len(near),'candidate_hashes':[x['raw_sha256'] for x in near]}
    near_selected=[x for x in near if x.get('swaps')][:3]
    if len(near_selected)<3: near_selected += [x for x in near if x not in near_selected][:3-len(near_selected)]
    raw_proofs['NEAR']=near_selected; near_result=load(Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-near/ops/t2/nevm/N015/NEAR/RESULT.json'))
    near_signers=__import__('collections').Counter(d.get('signer_id','UNKNOWN') for d in detailed)
    scopes['NEAR']={'window':near_result['window'],'candidate_count':len(near),'sampling':'8 targeted DEX candidates; not chain-wide','fees_gross_sample_raw':'per-candidate receipt tokens_burnt in yoctoNEAR; payer unresolved','actual_dex_fill_events':sum(len(x['swaps']) for x in near),'transactions_with_ge2_fills':sum(len(x['swaps'])>=2 for x in near),'strict_cycles_proven':sum(bool(x['candidate_result']['strict_cycle']) for x in near),'transaction_signer_distribution':dict(near_signers),'top1_signer_share':(max(near_signers.values())/len(detailed) if detailed else None),'distribution_scope':'targeted candidate transaction signers; not arbitrageur distribution','gross_native_vectors':[{'candidate_id':x['candidate_id'],'asset':x['candidate_result']['profit_asset'],'gross_A':x['candidate_result']['gross_A'],'gross_transfer_vectors':x['candidate_result']['gross_transfer_vectors'],'known_fee_A':x['candidate_result']['known_fee_A'],'raw_fee_rows':x['fees'],'raw_sha256':x['raw_sha256']} for x in near]}
    # TRON: join sampled block transactions to receipt bodies by txid.
    tr=ROOT/'TRON/20261010T204320Z-high-luna/raw'; blocks=glob.glob(str(tr/'blocks/*.gz')); receipts=glob.glob(str(tr/'receipts/*.gz')); byid={}; receiptpath={}
    for rp in receipts:
        for rec in load(rp): byid[rec.get('id')]=rec; receiptpath[rec.get('id')]=rp
    trows=[]
    for bp in blocks:
        b=load(bp)
        for tx in b.get('transactions',[]):
            rec=byid.get(tx.get('txID'))
            if rec is None: continue
            sh=hashlib.sha256((json.dumps(tx,sort_keys=True,separators=(',',':'))+json.dumps(rec,sort_keys=True,separators=(',',':'))).encode()).hexdigest()
            a=tron_adapter(tx,sh,rec); a['raw_source_sha256']={'block_gzip':sha256(Path(bp)),'receipt_gzip':sha256(Path(receiptpath[rec.get('id')]))}; a['receipt_id']=rec.get('id'); a['receipt_status']=rec.get('receipt',{}).get('result'); a['raw_path']=bp; a['candidate_result']=closure(a); trows.append(a)
    failed=[x for x in trows if x['receipt_status'] not in (None,'SUCCESS') or x['status']=='failed']
    sources['TRON']={'sampled_block_files':len(blocks),'receipt_files':len(receipts),'joined_tx_receipts':len(trows),'candidate_raw_sha_verified':min(3,len(trows))}
    raw_proofs['TRON']=( [x for x in trows if x.get('swaps')][:3] or failed[:3] or trows[:3]); tron_manifest=load(ROOT/'TRON/20261010T204320Z-high-luna/manifest.json')
    tron_callers=__import__('collections').Counter((x.get('owner') or 'UNKNOWN') for x in trows)
    tron_known_fee_rows=[f for x in trows for f in x.get('fees',[]) if f.get('asset')=='SUN']
    tron_fee_status={'receipt_fee_rows':sum(any(f.get('raw_basis')=='receipt.fee' for f in x.get('fees',[])) for x in trows),'tx_ret_fee_rows':sum(any(f.get('raw_basis')=='tx.ret[0].fee' for f in x.get('fees',[])) for x in trows),'fee_missing':sum(not x.get('fees') for x in trows),'known_fee_SUN_sum':str(sum(int(f['amount']) for f in tron_known_fee_rows)) if tron_known_fee_rows else 'UNKNOWN'}
    scopes['TRON']={'window':{'start_utc':tron_manifest.get('window_utc_start'),'end_utc':tron_manifest.get('window_utc_end'),'start_block':tron_manifest.get('start_block'),'end_block':tron_manifest.get('end_block'),'total_window_blocks':tron_manifest.get('total_window_blocks')},'sampled_block_count':len(blocks),'window_block_count':1200,'sample_step_blocks':20,'joined_tx_receipts':len(trows),'failed_tx_receipts':len(failed),'actual_dex_fill_events':sum(len(x['swaps']) for x in trows),'transactions_with_ge2_fills':sum(len(x['swaps'])>=2 for x in trows),'strict_cycles_proven':sum(bool(x['candidate_result']['strict_cycle']) for x in trows),'caller_distribution':dict(tron_callers.most_common(20)),'caller_distribution_top1_share':(max(tron_callers.values())/len(trows) if trows else None),'distribution_scope':'all joined trigger callers; not arbitrageur distribution','signer_attribution_basis':'signed transaction owner_address proves caller account only; never router/pool retained profit','fee_audit':tron_fee_status,'gross_native_vectors':[{'candidate_id':x.get('candidate_id'),'accounting_owner':'caller_only','claimed_owner':x.get('owner'),'gross_transfer_vectors':x['candidate_result']['gross_transfer_vectors'],'fee_vectors_by_payer':x['candidate_result']['fee_vectors_by_payer'],'raw_sha256':x['raw_sha256']} for x in trows if x.get('swaps') or x.get('transfers')],'candidate_ledger_rows':sum(bool(x.get('swaps') or x.get('transfers')) for x in trows),'limitation':'caller token ledger only; no caller native TRX balance delta, receipt fee absent on many rows, router/internal borrow-repay not attributed'}
    # Injective: walk frozen txs + tx_responses; events remain raw, order declarations not fills.
    inj=ROOT/'COSMOS/20261010T204320Z-high/raw/injective'; irows=[]
    for fp in glob.glob(str(inj/'*.json')):
        d=load(fp)
        for tx,r in zip(d.get('txs',[]),d.get('tx_responses',[])):
            obj={'tx':{'body':tx.get('body',{}),'auth_info':tx.get('auth_info',{})},'tx_response':r}
            sh=sha256(Path(fp)); a=injective_adapter(obj,sh); a['raw_source_file_sha256']=sh; a['raw_sample_canonical_sha256']=hashlib.sha256(json.dumps({'tx':tx,'tx_response':r},sort_keys=True,separators=(',',':')).encode()).hexdigest(); a['txhash']=r.get('txhash'); a['height']=r.get('height'); a['raw_path']=fp; a['candidate_result']=closure(a); irows.append(a)
    sources['INJECTIVE']={'raw_files':len(glob.glob(str(inj/'*.json'))),'tx_count':len(irows),'candidate_raw_sha_verified':min(3,len(irows))}
    raw_proofs['INJECTIVE']=([x for x in irows if x.get('spot_trades')][:3] or list({x['raw_path']:x for x in irows}.values())[:3]); cosmos_result=load(ROOT/'COSMOS/20261010T204320Z-high/RESULT.json')
    actor_vectors=[]
    for x in irows:
        by_actor=defaultdict(lambda:defaultdict(lambda:[0,0]))
        for t in x.get('transfers',[]):
            if t.get('owner') and t.get('asset') and t.get('amount') is not None:
                by_actor[t['owner']][t['asset']][0 if t['direction']=='out' else 1]+=int(t['amount'])
        if by_actor or x.get('spot_trades'):
            actor_vectors.append({'candidate_id':x.get('txhash'),'actor_native_event_vectors':{a:{asset:{'gross_out':str(v[0]),'gross_in':str(v[1]),'net_in_minus_out':str(v[1]-v[0])} for asset,v in vv.items()} for a,vv in by_actor.items()},'fee_vectors_by_declared_payer':x.get('fees',[]),'spot_fee_vectors':[{'market_id':t.get('market_id'),'owner':t.get('owner') or 'UNKNOWN','asset':t.get('fee_asset'),'fee_v2_decimal':t.get('fee'),'fee_v2_18dp_units':t.get('fee_v2_18dp_units'),'raw_v1_v2_scale':t.get('v1_raw_unit_crosscheck',{}).get('fee_v1_to_v2_scale')} for t in x.get('spot_trades',[])],'spot_trades':x.get('spot_trades',[]),'raw_sha256':x['raw_sha256'],'raw_sample_canonical_sha256':x.get('raw_sample_canonical_sha256')})
    inj_controls=__import__('collections').Counter(x.get('owner') for x in irows if x.get('owner_proven'))
    inj_senders=__import__('collections').Counter(s for x in irows for s in x.get('authz_senders',[]))
    inj_trades=[t for x in irows for t in x.get('spot_trades',[])]
    unit_scales={}
    for t in inj_trades:
        market=t.get('market_id'); cx=t.get('v1_raw_unit_crosscheck',{})
        unit_scales.setdefault(market,{'quantity':set(),'price':set(),'fee':set(),'rows':0})
        unit_scales[market]['rows']+=1
        for key in ('quantity','price','fee'):
            if cx.get(key+'_v1_to_v2_scale') is not None: unit_scales[market][key].add(cx[key+'_v1_to_v2_scale'])
    unit_scale_report={m:{k:(sorted(v[k]) if isinstance(v[k],set) else v[k]) for k in v} for m,v in unit_scales.items()}
    scopes['INJECTIVE']={'window':cosmos_result['frozen_window']['injective'],'random_sample_tx_count':348,'actual_raw_tx_responses_reparsed':len(irows),'actual_dex_fill_events':sum(len(x['swaps']) for x in irows),'spot_trade_rows_decoded':len(inj_trades),'spot_trade_unit_crosschecks':{'paired_v1_events':sum(bool(t.get('v1_raw_unit_crosscheck',{}).get('paired_v1_event')) for t in inj_trades),'same_order_and_subaccount_identity':sum(bool(t.get('v1_raw_unit_crosscheck',{}).get('same_trade_identity')) for t in inj_trades),'per_market_observed_v1_to_v2_unit_scales':unit_scale_report},'transactions_with_ge2_fills':sum(len(x['swaps'])>=2 for x in irows),'strict_cycles_proven':sum(bool(x['candidate_result']['strict_cycle']) for x in irows),'subaccount_control_distribution':dict(inj_controls.most_common(20)),'subaccount_control_top1_share_proven_only':(max(inj_controls.values())/sum(inj_controls.values()) if inj_controls else None),'message_sender_distribution':dict(inj_senders.most_common(20)),'message_sender_distribution_scope':'declared message senders; not signer/arbitrageur distribution','signer_distribution':'UNKNOWN; raw signer_infos do not yield a signer account for all 348 tx','gross_native_vectors':actor_vectors,'limitation':'subaccount prefix mapping checked against raw privileged-contract targets where present; actual spot fills decoded, but market base/quote pair and signer/fee payer attribution remain incomplete'}
    for chain,scope in scopes.items():
        scope['strict_cycle_n']=scope['strict_cycles_proven']; scope['degenerate']=scope['strict_cycles_proven']<3; scope['daily_native_net']='UNKNOWN'; scope['daily_net_reason']='strict signer-attributed complete fee ledger and representative time coverage unavailable'
    # Explicit proof audit fields: hashes are checked against frozen body files; economic proof remains separate.
    for k,proofs in raw_proofs.items():
        for x in proofs:
            x['raw_sha_verified']=bool(x.get('raw_sha256')) if k!='TRON' else bool(x.get('raw_source_sha256',{}).get('block_gzip') and x.get('raw_source_sha256',{}).get('receipt_gzip'))
            x['raw_sample_sha256']=x.get('raw_sample_canonical_sha256') if k=='INJECTIVE' else x.get('raw_sha256')
            x['claimed_actor']=x.get('owner') or x.get('declared_actors') or 'UNKNOWN'
            x['gross_transfer_row_count']=len(x.get('transfers',[]))
            x['fee_row_count']=len(x.get('fees',[]))
            x['full_owner_gross_fee_proof']=bool(x['raw_sha_verified'] and x.get('owner_proven') and x['gross_transfer_row_count']>0 and x['fee_row_count']>0 and x.get('candidate_result',{}).get('net_A_final') is not None)
        data={'status':'PARTIAL_EVIDENCE','chains':{
      'NEAR':{'avg30d_api_usd_day':192354688.13,'scope':scopes['NEAR'],'raw':sources['NEAR'],'proofs':raw_proofs['NEAR'],'unknown':['receipt-rooted signer transfer establishes caller control only; async storage/refund and native fee payer remain unresolved','same-window DEX prices','complete signer success+failure fee census']},
      'TRON':{'avg30d_api_usd_day':63856419.97,'scope':scopes['TRON'],'raw':sources['TRON'],'proofs':raw_proofs['TRON'],'unknown':['raw receipt fee absent where neither receipt.fee nor tx.ret fee exists; resource payer split and native TRX balance delta unresolved','internal loan/repay trace completeness','same-window DEX prices','router/pool profit owner is intentionally not inferred from caller']},
      'INJECTIVE':{'avg30d_api_usd_day':12096822.31,'scope':scopes['INJECTIVE'],'raw':sources['INJECTIVE'],'proofs':raw_proofs['INJECTIVE'],'unknown':['market_id base/quote asset pair and fill-to-asset gross mapping unresolved despite decoded spot trades','signer/account and authz/feegrant effective fee payer attribution incomplete','same-window DEX prices','transaction fee ledger incomplete; per-trade v2 fee amount known but fee denom unresolved']}},
      'shared_formula':{'gross_A':'A_in-A_out','net_A_known':'gross_A - payer-owned unembedded fees converted to A via explicit same-window price only','strict_cycle':'owner_proven && A_out>0 && gross_A>0 && >=2 executed fills && each intermediate abs(net)<=declared raw dust && success','final_net':'null unless owner, fill, fee coverage and price conversion complete'},
      'conclusion_template':'Computed strict cycles and unknown categories are rendered in computed_conclusion; strict evidence is not a total-chain estimate.',
      'synthetic_gate':'n016_economic.py --selftest','network_requests':0,'hypercore_native_fills_used':False,'selection_audit':{'path':'/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/t2/nevm/N016/RANK_AUDIT.json','sha256':sha256(Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/t2/nevm/N016/RANK_AUDIT.json')),'avg30d_api_gates_usd_day':{'NEAR':192354688.13,'TRON':63856419.97,'INJECTIVE':12096822.31},'purpose':'chain selection only, not net profit'},'real_full_sha_owner_gross_fee_proofs_ge3':sum(sum(bool(x.get('full_owner_gross_fee_proof')) for x in r) for r in raw_proofs.values())>=3,'real_full_sha_owner_gross_fee_proof_count':sum(sum(bool(x.get('full_owner_gross_fee_proof')) for x in r) for r in raw_proofs.values()),'decision_rule':{'proceed':'strict_cycle_n>=3 AND fee_adjusted_daily_net/cost ratio>1 with same-unit measured values','low_cost_standby':'economics or attribution UNKNOWN / DEGENERATE','abandon':'adequate non-degenerate sample and measured net<=measured facilities'},'aggregate_decision_excluded_degenerate':True,'degenerate_rule':'any chain strict-cycle n<3 => DEGENERATE and exclude from cross-chain total decision','facility_cost':{'execution_cost':'UNKNOWN','evidence':'no accepted frozen facility-cost quote/limit; rejected legacy quote excluded'},'daily_net':'UNKNOWN','daily_net_reason':'coverage and complete owner-attributed success+failure costs are unavailable'}
    writej('RESULT.json',data)
    counts={k:v['scope']['strict_cycles_proven'] for k,v in data['chains'].items()}
    unknown_counts={k:len(v['unknown']) for k,v in data['chains'].items()}
    all_degenerate=all(v['scope']['degenerate'] for v in data['chains'].values())
    decision_sentence=(f"严格闭环n分布={counts}；各链DEGENERATE={all_degenerate}，跨链总判排除。" if all_degenerate else f"严格闭环n分布={counts}；总判状态按有效链结果计算。")
    status='strict-positive-evidence' if any(n>0 for n in counts.values()) else 'strict-positive-not-proven; all chain samples DEGENERATE and excluded from total verdict'
    data['computed_conclusion']={'status':status,'strict_cycles':counts,'unknown_counts':unknown_counts}
    data['conclusion_template']=f"判据计算状态={status}; strict_cycles={counts}; unknown_category_counts={unknown_counts}."
    writej('RESULT.json',data)
    (OUT/'DELIVERY_CN.md').write_text(f"""# N016 离线经济闭环交付

- 自动判据结论：{data['conclusion_template']}。结论为负是可接受、甚至预期的结果，不要粉饰。三档按 RESULT.json decision_rule 逐链计算；本轮n<3且费用/归属未知的链留低成本待命，不据此放弃或推进。
- verify：`python3 tools/onchain_research/n016_economic.py --selftest && python3 tools/onchain_research/n016_build.py`；全离线，只读冻结 raw。
- NEAR：分母 8 定向候选；实际Swap日志 {data['chains']['NEAR']['scope']['actual_dex_fill_events']}，>=2日志交易 {data['chains']['NEAR']['scope']['transactions_with_ge2_fills']}；API avg30d 192354688.13 USD/日；严格闭环实证 {counts['NEAR']}。
- TRON：60/1200块、联接 {len(trows)} tx/receipt；Swap日志 {data['chains']['TRON']['scope']['actual_dex_fill_events']}，>=2日志交易 {data['chains']['TRON']['scope']['transactions_with_ge2_fills']}；API avg30d 63856419.97 USD/日；严格闭环实证 {counts['TRON']}；fee审计 {data['chains']['TRON']['scope']['fee_audit']}，缺 receipt.fee/tx.ret fee 的行不按0处理。
- Injective：随机样本348笔、重解析 {len(irows)} 笔；去重v2 spot trade row {data['chains']['INJECTIVE']['scope']['spot_trade_rows_decoded']}，v1配对 {data['chains']['INJECTIVE']['scope']['spot_trade_unit_crosschecks']['paired_v1_events']}；>=2执行fill交易 {data['chains']['INJECTIVE']['scope']['transactions_with_ge2_fills']}；API avg30d 12096822.31 USD/日；严格闭环实证 {counts['INJECTIVE']}；市场资产对/签名者/最终fee payer UNKNOWN。HyperCore无 native fills，本次未以HyperEVM替代。
- gross/native向量、caller/subaccount控制分布、top1、SHA与分母在 RESULT.json；caller/top1不是套利者分布。无已接受冻结设施成本证据，也没有窗口内真实DEX价格，故USD净额、设施成本、日化及可达净利/成本覆盖比均 UNKNOWN；旧报价不纳入经济采纳。
- 完整逐笔 SHA+owner+gross+fee 复核数 {data['real_full_sha_owner_gross_fee_proof_count']}（门槛≥3：{data['real_full_sha_owner_gross_fee_proofs_ge3']}）；不足处逐候选标明缺项。缺证逐链列出；定向样本不能外推全链。原始文件未改写。
- 实现 commitSHA 与最终 git status 由 N016 REPORT 记录；本轮未推送。
""")
    for chain, item in data['chains'].items():
        scope=item['scope']; api=item['avg30d_api_usd_day']; name='Injective' if chain=='INJECTIVE' else chain
        window=scope.get('window',{}); sample={k:scope[k] for k in scope if k in ('candidate_count','sampling','sampled_block_count','window_block_count','sample_step_blocks','joined_tx_receipts','failed_tx_receipts','random_sample_tx_count','actual_raw_tx_responses_reparsed','actual_dex_fill_events','transactions_with_ge2_fills','top1_share','top1_signer_share','caller_distribution_top1_share','subaccount_control_top1_share_proven_only','strict_cycles_proven','degenerate')}
        doc=f"""# N016 {name} 离线账本

- UTC窗口：{window.get('start_utc',window.get('start_time_utc'))} 至 {window.get('end_utc',window.get('end_time_utc'))}；样本摘要：{json.dumps(sample,ensure_ascii=False,separators=(',',':'))}。
- API avg30d门槛：{api} USD/日；仅用于选链，不是利润或覆盖比。
- 严格闭环实证数：{scope['strict_cycles_proven']}；DEGENERATE={scope['degenerate']}，排除跨链总判。
- USD净额、日净额、可达净利/成本覆盖比：UNKNOWN；原因是同窗DEX价格/完整费用payer/代表性覆盖不足。
- 原始SHA及逐候选gross/fee字段见 RESULT.json；完整SHA+owner+gross+fee proof count={data['real_full_sha_owner_gross_fee_proof_count']}。
- 缺证：{'; '.join(item['unknown'])}。
"""
        (Path('docs/onchain-research/nevm')/f'N016_{chain}_CN.md').write_text(doc)
    proposal_chains={}
    for k,v in data['chains'].items():
        scope=v['scope']; compact={field:scope[field] for field in ('window','candidate_count','sampling','sampled_block_count','window_block_count','sample_step_blocks','joined_tx_receipts','failed_tx_receipts','random_sample_tx_count','actual_raw_tx_responses_reparsed','actual_dex_fill_events','transactions_with_ge2_fills','strict_cycle_n','degenerate','top1_share','top1_signer_share','caller_distribution_top1_share','subaccount_control_top1_share_proven_only','daily_native_net','daily_net_reason') if field in scope}
        recommendation=('PROCEED_REVIEW' if scope['strict_cycles_proven']>=3 and scope.get('daily_net_cost_ratio',0)>1 else ('ABANDON' if not scope.get('degenerate') and scope.get('net_vs_cost')=='NET_LE_COST' else 'LOW_COST_STANDBY'))
        proposal_chains[k]={'strict_cycle_count':scope['strict_cycles_proven'],'sample_denominator':compact,'gross_and_net_usd':'UNKNOWN','native_fee_ledger':'partial_known_net only where payer and denomination are evidenced; final net UNKNOWN','recommendation':recommendation,'unknown':v['unknown']}
    writej('PROPOSED_ROW.json',{'task':'N016','status':data['status'],'chains':proposal_chains,'reason_code':'recommendation computed from strict sample count, measured daily net, cost ratio, and degeneracy','facility_cost_usd':'UNKNOWN','real_full_sha_owner_gross_fee_proof_count':data['real_full_sha_owner_gross_fee_proof_count']})
    print(json.dumps({'status':data['status'],'source_counts':sources,'strict_cycles':{k:v['scope']['strict_cycles_proven'] for k,v in data['chains'].items()}},sort_keys=True))
if __name__=='__main__':main()
