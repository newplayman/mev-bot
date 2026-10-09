#!/usr/bin/env python3
"""Strict, read-only Solana same-mint cycle candidate accounting for N012."""
import argparse, collections, datetime, gzip, hashlib, json, math, os, pathlib, re

DEX = {
 '675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8':'Raydium AMM v4',
 'CAMMCzo5YL8w4VFF8KVHrK22GGUsp5VTaW7grrKgrWqK':'Raydium CLMM',
 'CPMMoo8L3F4NbTegBCKVNunggL7H1ZpdTHKxQB5qKP1C':'Raydium CPMM',
 'whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc':'Orca Whirlpool',
 'LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo':'Meteora DLMM',
 'Eo7WjKq67rjJQSZxS6z3YkapzY3eMj6Xy8X5EQVn5UaB':'Meteora DAMM',
 'PhoeNiXZ8ByJGLkxNfZRnkUfjvmuYqLR89jjFHGqdXY':'Phoenix',
 '6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P':'Pump.fun Bonding Curve',
 'pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA':'PumpSwap AMM',
}
WSOL='So11111111111111111111111111111111111111112'; USDC='EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v'; USDT='Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB'
TOKEN_PROGRAMS={'TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA','TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb'}
JITO={'96gYZGLnJYVFmbjzopPSU6QiEV5fGqZNyN9nmNhvrZU5','HFqU5x63VTqvQss8hp11i4wVV8bD44PvwucfZ2bU7gRe','Cw8CFyM9FkoMi7K7Crf6HNQqf4uEMzpKw6QNghXLvLkY','ADaUMid9yfUytqMBgopwjb2DTLSokTSzL1zt6iGPaS49','DfXygSm4jCyNCybVYYK6DwvWqjKee8pbDmJGcLWNDXjh','ADuUkR4vqLUMWXxW9gh6D6L8pMSawimctcNZ5pGwDcEt','DttWaMuVvTiduZRnguLF7jNxTgiMBZ1hyAumKUiL2KRL','3AVi9Tg9Uo68tJfuvoKvqKNWKkC5wPdSSdeBnizKZ6jT8'}
B58='123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'; B58MAP={c:i for i,c in enumerate(B58)}
def b58(s):
    n=0
    for c in s: n=n*58+B58MAP[c]
    b=n.to_bytes((n.bit_length()+7)//8,'big') if n else b''
    return b'\0'*(len(s)-len(s.lstrip('1')))+b
def keys_for(tx):
    msg=tx['transaction']['message']; ks=[k.get('pubkey','') if isinstance(k,dict) else str(k) for k in msg.get('accountKeys',[])]
    ld=tx.get('meta',{}).get('loadedAddresses') or {}
    return msg,ks+[str(x) for x in ld.get('writable',[])]+[str(x) for x in ld.get('readonly',[])]
def dex_calls(logs):
    stack=[]; out=[]; ix=-1
    inv=re.compile(r'^Program (\S+) invoke \[(\d+)\]')
    ret=re.compile(r'^Program (\S+) (success|failed:.*)')
    for line in logs:
        m=inv.match(line)
        if m:
            pid,depth=m.group(1),int(m.group(2))
            if depth==1: ix+=1
            while stack and stack[-1]['depth']>=depth: stack.pop()
            stack.append({'pid':pid,'depth':depth,'ix':ix,'instr':None})
            continue
        m=ret.match(line)
        if m:
            if stack and stack[-1]['pid']==m.group(1):
                f=stack.pop()
                if m.group(2)=='success' and f['pid'] in DEX and f['instr'] and re.search(r'(swap|buy|sell|trade|fill)',f['instr'],re.I):
                    # A nested invocation of the same DEX program is only counted at the outer frame.
                    if not any(x['pid']==f['pid'] for x in stack): out.append({'program_id':f['pid'],'dex':DEX[f['pid']],'instruction':f['instr'],'top_ix':f['ix']})
            continue
        if stack and stack[-1]['pid'] in DEX:
            im=re.search(r'Program log: Instruction: (.+)',line)
            if im and stack[-1]['instr'] is None: stack[-1]['instr']=im.group(1).strip()
    return out
def owner_balances(meta, signer, keys):
    out=collections.defaultdict(int); decimals={}; rows={}
    for side in ('preTokenBalances','postTokenBalances'):
        for b in meta.get(side) or []:
            mint=b.get('mint'); owner=b.get('owner')
            if owner==signer:
                amt=int((b.get('uiTokenAmount') or {}).get('amount') or 0)
                out[(side,mint)]+=amt; decimals[mint]=(b.get('uiTokenAmount') or {}).get('decimals')
                rows[(side,mint)]=True
    mints={m for side,m in out}
    deltas={m:out[('postTokenBalances',m)]-out[('preTokenBalances',m)] for m in mints}
    return deltas,decimals

def token_transfers(tx, signer, keys):
    meta=tx.get('meta') or {}; msg=tx['transaction']['message']; logs=meta.get('logMessages') or []; calls=dex_calls(logs)
    # Token account metadata is account-level; absent owner metadata blocks proof.
    info={}
    for side in ('preTokenBalances','postTokenBalances'):
        for b in meta.get(side) or []:
            info[keys[b['accountIndex']]]={'mint':b.get('mint'),'owner':b.get('owner')}
    top=msg.get('instructions') or []; inn={x.get('index'):x.get('instructions') or [] for x in (meta.get('innerInstructions') or [])}
    transfer=[]
    for ix_i, ix in enumerate(top):
        top_p=ix.get('programIdIndex'); top_pid=keys[top_p] if isinstance(top_p,int) and top_p<len(keys) else ''
        # CPI stack from innerInstructions stackHeight; retains only active DEX ancestors.
        active=[(top_pid,1)] if top_pid else []
        seq=[(ix,0)]+[(z,j+1) for j,z in enumerate(inn.get(ix_i,[]))]
        for z,sub in seq:
            p=z.get('programIdIndex'); pid=keys[p] if isinstance(p,int) and p<len(keys) else ''
            if sub>0:
                height=int(z.get('stackHeight') or 2)
                while active and active[-1][1]>=height: active.pop()
                ancestors={pp for pp,hh in active}
                active.append((pid,height))
            else:
                ancestors={top_pid} if top_pid else set()
            if pid not in TOKEN_PROGRAMS: continue
            try: data=b58(z.get('data','')); typ=data[0]
            except Exception: continue
            ac=[keys[i] for i in z.get('accounts',[]) if isinstance(i,int) and i<len(keys)]
            if typ==3 and len(ac)>=3 and len(data)>=9: src,dst,amt=ac[0],ac[1],int.from_bytes(data[1:9],'little')
            elif typ==12 and len(ac)>=4 and len(data)>=9: src,dst,amt=ac[0],ac[2],int.from_bytes(data[1:9],'little')
            else: continue
            a,b=info.get(src,{}),info.get(dst,{})
            mint=a.get('mint') or b.get('mint')
            if not mint or (a.get('mint') and b.get('mint') and a['mint']!=b['mint']): continue
            # Transfer proof must be anchored in the DEX instruction's top-level call group.
            linked=[c for c in calls if c['top_ix']==ix_i and c['program_id'] in ancestors]
            transfer.append({'top_ix':ix_i,'sub_ix':sub,'mint':mint,'amount':amt,'src':src,'dst':dst,'src_owner':a.get('owner'),'dst_owner':b.get('owner'),'dex_calls':linked})
    return transfer,calls

def tip_lamports(msg, meta, keys, signer):
    # Parsed SystemProgram::Transfer instructions; only exact signer -> known Jito recipient counted.
    total=0; ins=list(msg.get('instructions') or [])
    for group in meta.get('innerInstructions') or []: ins.extend(group.get('instructions') or [])
    for ix in ins:
        p=ix.get('programIdIndex')
        if not isinstance(p,int) or p>=len(keys) or keys[p]!='11111111111111111111111111111111': continue
        ac=[keys[i] for i in ix.get('accounts',[]) if isinstance(i,int) and i<len(keys)]
        try: d=b58(ix.get('data',''))
        except Exception: continue
        if len(ac)>=2 and ac[0]==signer and ac[1] in JITO and len(d)>=12 and int.from_bytes(d[:4],'little')==2: total+=int.from_bytes(d[4:12],'little')
    return total

def native_rent_or_rebate_ambiguity(msg,meta,keys,signer):
    close=False; other=[]; create=False
    ins=list(msg.get('instructions') or [])
    for group in meta.get('innerInstructions') or []: ins.extend(group.get('instructions') or [])
    for ix in ins:
        p=ix.get('programIdIndex'); pid=keys[p] if isinstance(p,int) and p<len(keys) else ''
        try: data=b58(ix.get('data',''))
        except Exception: continue
        ac=[keys[i] for i in ix.get('accounts',[]) if isinstance(i,int) and i<len(keys)]
        if pid in TOKEN_PROGRAMS and data and data[0]==9: close=True
        if pid=='11111111111111111111111111111111' and len(data)>=4:
            op=int.from_bytes(data[:4],'little')
            if op==0 and len(ac)>=2 and ac[0]==signer: create=True
            if op==2 and len(data)>=12 and len(ac)>=2 and (ac[0]==signer or ac[1]==signer):
                counterparty=ac[1] if ac[0]==signer else ac[0]
                if counterparty not in JITO: other.append({'counterparty':counterparty,'lamports':int.from_bytes(data[4:12],'little'),'direction':'out' if ac[0]==signer else 'in'})
    return {'close_account':close,'system_create_account_from_signer':create,'non_jito_signer_system_transfers':other}

def analyze(data_root, out_root):
    plan=json.load(open(os.path.join(data_root,'sampling_plan.json'))); start,end=plan['block_time_start'],plan['block_time_end']; sample=set(plan['sampled_slots']); pop=plan['total_slots_in_window']
    raw=os.path.join(data_root,'run2','raw'); files=sorted(pathlib.Path(raw).glob('slot_*.json.gz'))
    # Frozen prices and source digests; no network requests.
    pm=json.load(open(os.path.join(data_root,'n007_accounting_20261009_194304Z','prices','manifest.json')))
    solprice=pm['sol_usdt']['vwap_usd']; usdprice=pm['usdc_usdt']['peg_usd']
    results=[]; tx_count=failed=0; covered=[]; vdist=collections.Counter(); missing=collections.Counter(); dex_total=0; multi_dex_tx_count=0; unknown_path=0
    for path in files:
        slot=int(path.name.removesuffix('.json.gz').split('_')[1])
        if slot not in sample: continue
        with gzip.open(path,'rt') as f: block=json.load(f).get('result') or {}
        bt=block.get('blockTime')
        if bt is None or not start<=bt<=end: continue
        covered.append(slot)
        for tx in block.get('transactions') or []:
            tx_count+=1; vdist[str(tx.get('version','legacy'))]+=1
            meta=tx.get('meta') or {}
            if meta.get('err') is not None: failed+=1; continue
            msg,keys=keys_for(tx); signer=keys[0] if keys else ''
            if not signer: continue
            deltas,decimals=owner_balances(meta,signer,keys)
            transfers,calls=token_transfers(tx,signer,keys); dex_total+=len(calls)
            if len(calls)>=2: multi_dex_tx_count+=1
            if len(calls)<2: continue
            native_amb=native_rent_or_rebate_ambiguity(msg,meta,keys,signer)
            if native_amb['close_account']: missing['close_account_ambiguous']+=1
            if native_amb['system_create_account_from_signer']: missing['rent_create_ambiguous']+=1
            if native_amb['non_jito_signer_system_transfers']: missing['non_jito_system_transfer_ambiguous']+=1
            if native_amb['close_account'] or native_amb['system_create_account_from_signer'] or native_amb['non_jito_signer_system_transfers']: continue
            # Candidate A must have a positive aggregate owner delta and explicit same-mint owner outflow/inflow
            # linked to successful known DEX swap callframes. Pool / router owners never qualify as actor.
            for mint,delta in deltas.items():
                if delta<=0: continue
                all_a=[t for t in transfers if t['mint']==mint and (t['src_owner']==signer or t['dst_owner']==signer)]
                if any(not t['dex_calls'] for t in all_a):
                    missing['A_transfer_outside_dex_frame']+=1
                    continue
                outs=[t for t in all_a if t['src_owner']==signer and t['dst_owner'] and t['dst_owner']!=signer]
                ins=[t for t in all_a if t['dst_owner']==signer and t['src_owner'] and t['src_owner']!=signer]
                paired=[(o,i) for o in outs for i in ins if (o['top_ix'],o['sub_ix']) < (i['top_ix'],i['sub_ix'])]
                if not paired: continue
                a_out_units=sum(t['amount'] for t in outs); a_in_units=sum(t['amount'] for t in ins)
                if a_in_units-a_out_units != delta:
                    missing['A_transfer_delta_mismatch']+=1
                    continue
                intermediates={m:d for m,d in deltas.items() if m!=mint and d!=0}
                if intermediates: continue
                # Native SOL is fee payer balance: net it against exact meta fee + identified Jito tip.
                pre=meta.get('preBalances') or []; post=meta.get('postBalances') or []
                native_delta=(post[0]-pre[0]) if pre and post else None
                fee=int(meta.get('fee') or 0); tip=tip_lamports(msg,meta,keys,signer)
                if native_delta is None: missing['native_balance']+=1; continue
                native_residual=native_delta+fee+tip
                # Declared dust is exact zero for SPL intermediates and <=1,000 lamports for fee-adjusted SOL.
                if abs(native_residual)>1000: continue
                price=solprice if mint==WSOL else (usdprice if mint in (USDC,USDT) else 0.0)
                dec=decimals.get(mint)
                if dec is None: missing['A_decimals']+=1; continue
                amount_units=int(delta); usd=amount_units/(10**dec)*price
                top_ixs=sorted({o['top_ix'] for o,i in paired}|{i['top_ix'] for o,i in paired})
                path_proof={'signer_owned_outflows':outs,'signer_owned_inflows':ins,'out_units':a_out_units,'in_units':a_in_units,'transfer_net_units':a_in_units-a_out_units,'balance_delta_units':int(delta),'exact_match':a_in_units-a_out_units==delta}
                sig=(tx.get('transaction',{}).get('signatures') or [''])[0]
                results.append({'signature':sig,'solscan':f'https://solscan.io/tx/{sig}','slot':slot,'block_time':bt,'signer_fee_payer':signer,'asset_a_mint':mint,'asset_a_decimals':dec,'asset_a_net_positive_units':amount_units,'asset_a_delta_decimal':amount_units/(10**dec),'asset_a_usd':usd,'price_usd':price if price else None,'priced':price>0,'meta_fee_lamports':fee,'jito_tip_lamports':tip,'native_sol_delta_lamports':native_delta,'fee_tip_adjusted_native_residual_lamports':native_residual,'intermediate_token_deltas_units':intermediates,'all_signer_mint_deltas_units':deltas,'dex_calls':calls,'a_transfer_path':path_proof,'program_cluster_basis':'DEX protocol IDs invoked; on-chain program upgrade authority not present in frozen RPC response, ownership UNKNOWN','raw_file':path.name})
    # Dedupe same transaction if a mint appeared in more than one aggregation branch (should not occur).
    dedup={(r['signature'],r['asset_a_mint']):r for r in results}; results=list(dedup.values())
    total_sample=len(covered); rate=total_sample/pop if pop else 0
    pos=[r for r in results if r['asset_a_usd']>0]; unknown=[r for r in results if not r['priced']]
    daily=sum(r['asset_a_usd'] for r in pos)/rate if rate else 0
    # Largest 1% trimming: remove ceil(0.01*n) transactions from candidate USD-positive set, by USD descending.
    trim_n=math.ceil(len(pos)*.01); trimmed=sorted(pos,key=lambda r:r['asset_a_usd'],reverse=True)[trim_n:]
    daily_trim=sum(r['asset_a_usd'] for r in trimmed)/rate if rate else 0
    signer=collections.defaultdict(list); program=collections.defaultdict(list)
    for r in results:
        signer[r['signer_fee_payer']].append(r)
        if r['dex_calls']: program[r['dex_calls'][0]['program_id']].append(r)
    def clusters(groups):
        rows=[]
        for k,rs in groups.items():
            usd=sum(r['asset_a_usd'] for r in rs)
            rows.append({'cluster':k,'candidate_txs':len(rs),'known_priced_usd_sample':usd,'share_of_priced_positive_usd':usd/sum(x['asset_a_usd'] for x in pos) if pos and sum(x['asset_a_usd'] for x in pos)>0 else None})
        return sorted(rows,key=lambda x:(x['known_priced_usd_sample'],x['candidate_txs']),reverse=True)
    rawsha={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in [pathlib.Path(data_root,'sampling_plan.json'),pathlib.Path(pm['sol_usdt']['local_gz']),pathlib.Path(pm['usdc_usdt']['local_gz'])]}
    os.makedirs(out_root,exist_ok=True)
    rawhashes={}
    for rec in results:
        if rec['raw_file'] not in rawhashes:
            with open(os.path.join(raw,rec['raw_file']),'rb') as rf: rawhashes[rec['raw_file']]=hashlib.sha256(rf.read()).hexdigest()
        rec['raw_file_sha256']=rawhashes[rec['raw_file']]
    with gzip.open(os.path.join(out_root,'candidates.jsonl.gz'),'wt',encoding='utf8') as f:
        for r in sorted(results,key=lambda r:(r['asset_a_usd'],r['asset_a_net_positive_units']),reverse=True): f.write(json.dumps(r,separators=(',',':'))+'\n')
    summary={'chain':'SOL','task':'N012_STRICT_SAME_MINT_CYCLE_CANDIDATES','window_utc':[plan['utc_start'],plan['utc_end']],'sampling':{'target_slots':plan['target_slots'],'population_slots':pop,'sample_plan_count':len(sample),'observed_frozen_slots_in_window':total_sample,'coverage_of_window_slots':rate,'coverage_of_target_pct':total_sample/plan['target_slots'] if plan['target_slots'] else None,'expansion_factor':1/rate if rate else None},'txs':{'count':tx_count,'failed':failed,'version_distribution':dict(vdist),'known_dex_swap_callframes':dex_total,'transactions_with_at_least_two_known_successful_dex_swap_callframes':multi_dex_tx_count,'strict_cycle_candidates':len(results),'priced_candidates':len(pos),'unpriced_candidates':len(unknown),'unknown_missing_counts':dict(missing)},'method':{'actor':'fee payer only','A':'same SPL mint, signer-owned accounts aggregated, A delta >0, all signer transfers in exact net match and DEX-frame linked','proof':'actual SPL transfer out and later in, both involving signer-owned account and counterpart with known owner, and each top-level group contains a successful known DEX swap frame','intermediate_token_dust_units':0,'fee_adjusted_native_dust_lamports':1000,'rent_close_create_and_non_jito_signer_system_transfers':'excluded as ambiguous','pool_router_owner_income_excluded':True,'program_ownership':'UNKNOWN; program cluster attribution is first successful DEX swap program ID per transaction, not asserted self-owned programs'},'price_cache':{'sol_usdt_vwap_usd':solprice,'usdc_usdt_peg_usd':usdprice,'source':'frozen N007 Binance 1h cache; only pre-existing local cache, no new network request','cache_files_sha256':rawsha},'upper_bound':{'sample_priced_positive_usd':sum(r['asset_a_usd'] for r in pos),'sample_unpriced_candidate_count':len(unknown),'daily_usd':daily,'trim_definition':'sort priced positive candidates by asset-A USD descending; remove ceil(1% * priced-positive candidate count)','trimmed_count':trim_n,'trimmed_daily_usd':daily_trim,'fees_and_tips':'not deducted; for SPL A they are separate SOL costs; fee/tip amounts retained per candidate','interpretation':'sampling extrapolation of strict observed candidates, not full-chain realized profit and not reachable profit'},'clusters':{'signer_count':len(signer),'program_id_count':len(program),'top_signer':clusters(signer)[:20],'top_program_protocol_id':clusters(program)[:20]},'candidates_file':'candidates.jsonl.gz','raw_selection_sha256':rawsha,'candidate_raw_gzip_sha256_count':len(rawhashes)}
    with open(os.path.join(out_root,'summary.json'),'w') as f: json.dump(summary,f,indent=2)
    return summary,results
if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--data-root',required=True); p.add_argument('--out-root',required=True); a=p.parse_args(); s,r=analyze(a.data_root,a.out_root); print(json.dumps(s,indent=2))
