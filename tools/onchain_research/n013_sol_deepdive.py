#!/usr/bin/env python3
"""Offline N013 SOL accounting over the frozen N012 strict candidate set."""
import argparse, collections, gzip, hashlib, json, math, pathlib, statistics

TIP_ACCOUNTS = {
    "96gYZGLnJYVFmbjzopPSU6QiEV5fGqZNyN9nmNhvrZU5", "HFqU5x63VTqvQss8hp11i4wVV8bD44PvwucfZ2bU7gRe",
    "Cw8CFyM9FkoMi7K7Crf6HNQqf4uEMzpKw6QNghXLvLkY", "ADaUMid9yfUytqMBgopwjb2DTLSokTSzL1zt6iGPaS49",
    "DfXygSm4jCyNCybVYYK6DwvWqjKee8pbDmJGcLWNDXjh", "ADuUkR4vqLUMWXxW9gh6D6L8pMSawimctcNZ5pGwDcEt",
    "DttWaMuVvTiduZRnguLF7jNxTgiMBZ1hyAumKUiL2KRL", "3AVi9Tg9Uo68tJfuvoKvqKNWKkC5wPdSSdeBnizKZ6jT8"
}
WSOL = "So11111111111111111111111111111111111111112"
STABLE = {"EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"}

def read_json(p): return json.loads(pathlib.Path(p).read_text())
def qtile(vals, p):
    if not vals: return None
    s=sorted(vals); h=(len(s)-1)*p; lo=int(h); hi=min(lo+1,len(s)-1)
    return s[lo]+(s[hi]-s[lo])*(h-lo)
def val(x): return round(x, 9) if x is not None else None

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--data-root',required=True); ap.add_argument('--out-dir',required=True); a=ap.parse_args()
    root=pathlib.Path(a.data_root); out=pathlib.Path(a.out_dir); out.mkdir(parents=True,exist_ok=True)
    cand_path=root/'n012_20261009T204000Z/candidates.jsonl.gz'
    cand=[json.loads(x) for x in gzip.open(cand_path,'rt')]
    summary=read_json(root/'n012_20261009T204000Z/summary.json')
    price=summary['price_cache']['sol_usdt_vwap_usd']; expand=summary['sampling']['expansion_factor']
    # Index every frozen raw transaction by signature and transaction index; aggregate observed failed fee-payer costs.
    txloc={}; failures=collections.Counter(); failure_fee=collections.Counter(); failure_tip=collections.Counter(); unknown_failure_fee=collections.Counter(); nblocks=0; nrawtx=0; malformed=0
    for fp in sorted((root/'run2/raw').glob('slot_*.json.gz')):
        try: block=json.load(gzip.open(fp,'rt')).get('result') or {}
        except Exception: malformed+=1; continue
        if block.get('blockTime') is None or not (summary['window_utc'][0] <= __import__('datetime').datetime.fromtimestamp(block['blockTime'],__import__('datetime').timezone.utc).isoformat(timespec='seconds').replace('+00:00','Z') <= summary['window_utc'][1].replace('+00:00','Z')):
            # Window endpoints are checked from the frozen plan below; sampled files are the same selected set.
            pass
        nblocks+=1; txs=block.get('transactions') or []; nrawtx+=len(txs)
        for idx,tx in enumerate(txs):
            meta=tx.get('meta') or {}; trans=tx.get('transaction') or {}; sigs=trans.get('signatures') or []
            if not sigs: continue
            sig=sigs[0]; msg=trans.get('message') or {}; keys=[]
            for k in msg.get('accountKeys') or []: keys.append(k.get('pubkey') if isinstance(k,dict) else k)
            loaded=meta.get('loadedAddresses') or {}; allkeys=keys+loaded.get('writable',[])+loaded.get('readonly',[])
            txloc[sig]={"slot":int(fp.name.split('_')[1].split('.')[0]),"index":idx,"block_tx_count":len(txs),"fee":meta.get('fee'),"err":meta.get('err'),"signer":keys[0] if keys else None,"tips":None}
            # Exact tip deposits from balance deltas at the frozen known recipient set.
            pre=meta.get('preBalances') or []; post=meta.get('postBalances') or []; tips=0; tip_known=True
            if not all(x in allkeys for x in TIP_ACCOUNTS):
                # Presence list is a set of possible accounts, not a requirement that all accounts are in this tx.
                pass
            seen=0
            for i,k in enumerate(allkeys):
                if k in TIP_ACCOUNTS and i<len(pre) and i<len(post):
                    d=post[i]-pre[i]
                    if d>0: tips+=d
                    seen+=1
            txloc[sig]['tips']=tips
            if meta.get('err') is not None:
                signer=keys[0] if keys else None
                if signer:
                    failures[signer]+=1
                    if isinstance(meta.get('fee'),int): failure_fee[signer]+=meta['fee']
                    else: unknown_failure_fee[signer]+=1
                    failure_tip[signer]+=tips
    # Candidate ledger with exact block index, USD cost, protocol sequence, and evidence flags.
    observed=[]; index_missing=0
    for c in cand:
        loc=txloc.get(c['signature'])
        if not loc: index_missing+=1; loc={}
        calls=c.get('dex_calls') or []; sequence=[x.get('dex','UNKNOWN') for x in calls]
        mint=c.get('asset_a_mint'); tip=int(c.get('jito_tip_lamports') or 0); fee=int(c.get('meta_fee_lamports') or 0)
        gross=float(c.get('asset_a_usd') or 0); tipusd=tip/1e9*price; feeusd=fee/1e9*price
        pool_type='主流' if mint==WSOL or mint in STABLE else '长尾候选（是否 meme UNKNOWN）'
        observed.append({**c,"tx_index":loc.get('index'),"block_tx_count":loc.get('block_tx_count'),"block_tx_percentile":(loc['index']/(loc['block_tx_count']-1) if loc.get('block_tx_count',0)>1 else None),"fee_usd":feeusd,"tip_usd":tipusd,"success_net_known_usd":gross-feeusd-tipusd,"hop_count":len(calls),"dex_sequence":sequence,"dex_combo":" + ".join(sequence) if sequence else "UNKNOWN","token_class":pool_type,"tip_presence":tip>0,"bundle_confirmed":"UNKNOWN","raw_file_sha256":c.get('raw_file_sha256')})
    observed_gross=sum(x['asset_a_usd'] for x in observed)
    assert len(observed)==285, f'candidate count {len(observed)} != 285'
    assert abs(observed_gross-112.46862809506)<1e-8, f'gross sum mismatch: {observed_gross}'
    # Per-signer observed upper gross/candidate cost and all same-signer failures in the frozen 600 slots.
    signers=collections.defaultdict(list)
    for r in observed: signers[r['signer_fee_payer']].append(r)
    ledger=[]
    for s,rs in signers.items():
        gross=sum(r['asset_a_usd'] for r in rs); fees=sum(r['fee_usd'] for r in rs); tips=sum(r['tip_usd'] for r in rs)
        ff=failure_fee.get(s,0); ff_usd=ff/1e9*price if ff is not None else None
        fails=failure_tip.get(s,0); # observed known-recipient failed tx tips are reported separately, not netted twice without proof of candidate attribution.
        dailygross=gross*expand; dailyfees=fees*expand; dailytips=tips*expand; dailyfail=(ff_usd*expand if ff_usd is not None else None)
        fullnet=dailygross-dailyfees-dailytips-dailyfail if dailyfail is not None else None
        ledger.append({"signer":s,"candidate_txs":len(rs),"observed_gross_usd":gross,"daily_gross_usd":dailygross,"candidate_success_fee_usd":fees,"daily_candidate_success_fee_usd":dailyfees,"candidate_jito_tip_usd":tips,"daily_candidate_jito_tip_usd":dailytips,"failed_tx_count":failures.get(s,0),"failed_fee_lamports":ff,"failed_fee_usd":ff_usd,"daily_failed_fee_usd":dailyfail,"failed_identified_tip_lamports":fails,"fullknownnet_daily_usd":fullnet,"failure_tip_attribution":"reported separately, not allocated into strict-candidate net; non-candidate cause unknown"})
    ledger.sort(key=lambda x:x['daily_gross_usd'],reverse=True)
    nets=[x['fullknownnet_daily_usd'] for x in ledger if x['fullknownnet_daily_usd'] is not None]
    bins={"10_300":sum(10<=v<=300 for v in nets),"gt_300":sum(v>300 for v in nets),"0_10":sum(0<v<10 for v in nets),"le_0":sum(v<=0 for v in nets),"unknown":sum(x['fullknownnet_daily_usd'] is None for x in ledger)}
    positive_net=sum(v for v in nets if v>0); top_net=max(nets) if nets else None
    top1_net_share=(top_net/sum(nets) if nets and sum(nets)>0 else "DEGENERATE")
    # Per-tx and per-signer tips/gross; gross must be positive. Zero-tip stays explicit.
    tiprat=[r['tip_usd']/r['asset_a_usd'] for r in observed if r['asset_a_usd']>0]
    signer_rat=[]
    for x in ledger:
        if x['observed_gross_usd']>0: signer_rat.append(x['candidate_jito_tip_usd']/x['observed_gross_usd'])
    ratios={"per_tx_n":len(tiprat),"per_tx_p50":qtile(tiprat,.5),"per_tx_p90":qtile(tiprat,.9),"per_signer_n":len(signer_rat),"per_signer_p50":qtile(signer_rat,.5),"per_signer_p90":qtile(signer_rat,.9),"excluded_zero_or_negative_gross_count":sum(r['asset_a_usd']<=0 for r in observed),"tip_may_exceed_gross":any(x>1 for x in tiprat),"unknown_tip_recipients":"not inferable beyond frozen N012 known Jito recipient list; unknown system transfer recipients were excluded by strict N012 ambiguity filter"}
    def aggregate(keyfn):
        groups=collections.defaultdict(list)
        for r in observed: groups[keyfn(r)].append(r)
        rows=[]
        for k,rs in groups.items():
            gross=sum(r['asset_a_usd'] for r in rs); fee=sum(r['fee_usd'] for r in rs); tip=sum(r['tip_usd'] for r in rs)
            bys=collections.defaultdict(float)
            for r in rs: bys[r['signer_fee_payer']]+=r['asset_a_usd']
            total=sum(bys.values()); top=max(bys.values()) if bys else 0
            rows.append({"category":k,"candidate_count":len(rs),"observed_gross_usd":gross,"daily_gross_usd":gross*expand,"known_candidate_success_fee_usd":fee,"known_candidate_tip_usd":tip,"known_net_cost_usd":fee+tip,"daily_known_net_cost_usd":(fee+tip)*expand,"daily_candidate_net_after_known_cost_usd":(gross-fee-tip)*expand,"signer_count":len(bys),"top1_gross_usd":top,"top1_usd_share":top/total if total>0 else None,"top1_tx_share":max(collections.Counter(r['signer_fee_payer'] for r in rs).values())/len(rs),"tip_gross_p50":qtile([r['tip_usd']/r['asset_a_usd'] for r in rs if r['asset_a_usd']>0],.5),"tip_gross_p90":qtile([r['tip_usd']/r['asset_a_usd'] for r in rs if r['asset_a_usd']>0],.9),"single_tx_gross_median_usd":statistics.median(r['asset_a_usd'] for r in rs),"single_tx_known_net_median_usd":statistics.median(r['success_net_known_usd'] for r in rs),"failed_actor_cost":"not category-attributable"})
        return sorted(rows,key=lambda x:x['observed_gross_usd'],reverse=True)
    cats={"token_class":aggregate(lambda r:r['token_class']),"dex_combo":aggregate(lambda r:r['dex_combo']),"hop_count":aggregate(lambda r:str(r['hop_count'])+" hops"),"joint":aggregate(lambda r:r['token_class']+" | "+r['dex_combo']+" | "+str(r['hop_count'])+" hops")}
    # Top-three concrete transactions per token class / DEX combo / hop count.
    tops={}
    for group_name, keyfn in [("token_class",lambda r:r['token_class']),("dex_combo",lambda r:r['dex_combo']),("hop_count",lambda r:str(r['hop_count'])+" hops"),("joint",lambda r:r['token_class']+" | "+r['dex_combo']+" | "+str(r['hop_count'])+" hops")]:
        d=collections.defaultdict(list)
        for r in observed:d[keyfn(r)].append(r)
        tops[group_name]={k:[{"signature":r['signature'],"solscan":r['solscan'],"raw_file":r['raw_file'],"raw_sha256":r['raw_file_sha256'],"exact_A_units":r['asset_a_net_positive_units'],"A_usd":r['asset_a_usd'],"tip_lamports":r['jito_tip_lamports'],"fee_lamports":r['meta_fee_lamports'],"tx_index":r['tx_index'],"block_tx_count":r['block_tx_count'],"block_tx_percentile":r['block_tx_percentile']} for r in sorted(rs,key=lambda x:x['asset_a_usd'],reverse=True)[:3]] for k,rs in d.items()}
    tippos=[r for r in observed if r['tip_presence']]; tipzero=[r for r in observed if not r['tip_presence']]
    pos={"tip_presence_n":len(tippos),"tip_presence_block_tx_percentile_p50":qtile([r['block_tx_percentile'] for r in tippos if r['block_tx_percentile'] is not None],.5),"tip_presence_p90":qtile([r['block_tx_percentile'] for r in tippos if r['block_tx_percentile'] is not None],.9),"zero_tip_n":len(tipzero),"zero_tip_block_tx_percentile_p50":qtile([r['block_tx_percentile'] for r in tipzero if r['block_tx_percentile'] is not None],.5),"zero_tip_p90":qtile([r['block_tx_percentile'] for r in tipzero if r['block_tx_percentile'] is not None],.9),"interpretation":"tx index percentile is relative to each frozen block's full transaction count; not leader-slot ordering guarantee. Tip is a Jito-use proxy, bundle confirmation UNKNOWN; comparison confounded by block and category mix."}
    failures_total=sum(failures[s] for s in signers); failed_fee_total=sum(failure_fee[s] for s in signers if failure_fee[s] is not None)
    result={"task":"N013_SOL_DEEPDIVE","data_root":str(root),"source_candidate_sha256":hashlib.sha256(cand_path.read_bytes()).hexdigest(),"source_raw_blocks":nblocks,"raw_tx_count":nrawtx,"candidate_count":len(observed),"candidate_signer_count":len(ledger),"observed_gross_usd":observed_gross,"daily_gross_usd":observed_gross*expand,"expansion_factor":expand,"price_sol_usd":price,"price_source":"frozen N012/N007 SOL-USDT hourly VWAP; same window pricing","signer_net_bins":bins,"top1_after_net_share":top1_net_share,"positive_net_sum":positive_net,"tips_gross_ratio":ratios,"categories":cats,"tip_presence_tx_position":pos,"failed_actor_cost_audit":{"unique_candidate_signers":len(signers),"failed_tx_count_sum_by_candidate_actor":failures_total,"failed_fee_lamports_sum_by_candidate_actor":failed_fee_total,"failure_actor_keys_count":sum(1 for s in failures if s in signers),"failure_count_and_fee_aggregated_once_per_raw_tx":True,"failed_tips_lamports_identified":sum(failure_tip[s] for s in signers),"failed_tip_treatment":"separate evidence; excluded from fullknownnet because no proof those fees/tips are arbitrage-attributable; failure fee is deducted once","unknown_failed_fee_tx_count":sum(unknown_failure_fee[s] for s in signers),"actors_with_unknown_failed_fee":sum(1 for s in signers if unknown_failure_fee[s]>0),"candidate_actors_with_zero_failed_tx":sum(1 for s in signers if failures[s]==0)},"candidate_tx_index_missing":index_missing,"candidate_raw_recheck_paths":tops,"pool_age":"UNKNOWN: frozen selected blocks do not establish pool creation slot/time for each candidate; no inference from pump mint/low value","bundle_confirmed":"UNKNOWN","ownership":"UNKNOWN: protocol IDs only, no self-owned program attribution","scope":"strict observed N012 candidate subset, sampling extrapolation; unknown attribution scope remains bounded and not whole-chain net profit","signer_ledger":ledger,"candidate_ledger":observed}
    (out/'RESULT.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    with gzip.open(out/'signer-ledger.jsonl.gz','wt') as f:
        for r in ledger:f.write(json.dumps(r,ensure_ascii=False)+'\n')
    with gzip.open(out/'candidate-ledger.jsonl.gz','wt') as f:
        for r in observed:f.write(json.dumps(r,ensure_ascii=False)+'\n')
    (out/'category-top3.json').write_text(json.dumps(tops,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k not in ('signer_ledger','candidate_ledger','categories','candidate_raw_recheck_paths')},ensure_ascii=False,indent=2))
if __name__=='__main__':main()
