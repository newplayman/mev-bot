#!/usr/bin/env python3
"""Offline normalized economic-closure ledger and N016 raw adapters."""
from __future__ import annotations
import argparse, gzip, hashlib, json, base64
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path


def closure(candidate: dict) -> dict:
    """Conservative shared decision function over normalized raw-evidence rows.

    transfers: {owner, asset, direction: out|in, amount}; swaps: {id, executed,
    owner, evidence}; fees: {payer, asset, amount, status, kind, included_in_native_net}.
    Unknown identity, payer, fee, price and ownership remain explicit.
    """
    flows=defaultdict(lambda:[Decimal(0),Decimal(0)])
    unknown=[]; fee_by_owner=defaultdict(lambda:defaultdict(Decimal)); fee_missing=Counter()
    owner=candidate.get('owner'); owner_proven=bool(owner and candidate.get('owner_proven'))
    for t in candidate.get('transfers',[]):
        if not t.get('owner') or not t.get('asset') or t.get('amount') is None:
            unknown.append('transfer_identity_or_amount_missing'); continue
        if t.get('is_fee'): continue
        if t['owner'] != owner: continue
        d=t.get('direction')
        if d not in ('in','out'): unknown.append('transfer_direction_unknown'); continue
        flows[t['asset']][0 if d=='out' else 1] += Decimal(str(t['amount']))
    for f in candidate.get('fees',[]):
        if f.get('payer') is None:
            fee_missing[str(f.get('status','unknown'))]+=1; unknown.append('fee_payer_unknown'); continue
        if f['payer'] != owner: continue
        if f.get('amount') is None or not f.get('asset'):
            fee_missing[str(f.get('status','unknown'))]+=1; unknown.append('owner_fee_amount_or_asset_unknown'); continue
        # Native balance inclusion is declarative evidence: do not debit twice.
        if f.get('included_in_native_net'): continue
        fee_by_owner[owner][f['asset']] += Decimal(str(f['amount']))
    # A fill is admissible only once, on a successful candidate, and only when
    # its owner is the same proven owner whose gross vector is being closed.
    seen_fill_ids=set(); swaps=[]
    for s in candidate.get('swaps',[]):
        fid=s.get('id')
        if (candidate.get('status')=='success' and owner_proven and s.get('executed') is True
            and s.get('evidence') and s.get('owner')==owner and fid is not None and fid not in seen_fill_ids):
            seen_fill_ids.add(fid); swaps.append(s)
    A=candidate.get('profit_asset')
    gross_A_out,gross_A_in=flows[A] if A else (Decimal(0),Decimal(0))
    gross_A=gross_A_in-gross_A_out
    gross_vectors={asset:{'gross_out':str(vals[0]),'gross_in':str(vals[1]),'net_in_minus_out':str(vals[1]-vals[0])} for asset,vals in flows.items()}
    dust={k:Decimal(str(v)) for k,v in candidate.get('dust',{}).items()}
    intermediate={a:v[1]-v[0] for a,v in flows.items() if a!=A}
    intermediate_ok=all(abs(net)<=dust.get(a,Decimal(0)) for a,net in intermediate.items())
    strict=bool(owner_proven and A and gross_A_out>0 and gross_A>0 and len(swaps)>=2 and intermediate_ok and candidate.get('status')=='success')
    if not owner_proven: unknown.append('owner_control_unproven')
    if A is None: unknown.append('profit_asset_unknown')
    if len(swaps)<2: unknown.append('fewer_than_two_executed_dex_fills')
    if not intermediate_ok: unknown.append('intermediate_asset_net_exceeds_declared_dust')
    # Fee conversion only through explicit same-window price rows, never stablecoin par.
    prices={k:Decimal(str(v)) for k,v in candidate.get('same_window_prices_to_A',{}).items() if v is not None}
    known_fee_A=Decimal(0); all_fee_converted=True
    for asset,amount in fee_by_owner[owner].items() if owner else []:
        if asset==A: known_fee_A+=amount
        elif asset in prices: known_fee_A+=amount*prices[asset]
        else: all_fee_converted=False
    missing=bool(fee_missing or candidate.get('fee_coverage_complete') is not True)
    net_A=gross_A-known_fee_A
    classification='strict_cycle' if strict else ('partial_known_net' if gross_A!=0 or fee_by_owner else 'not_proven')
    if strict and (missing or not all_fee_converted): classification='partial_known_net'
    return {'candidate_id':candidate.get('candidate_id'),'owner':owner if owner_proven else None,'owner_proven':owner_proven,
      'status':candidate.get('status'),'claimed_owner':owner,'profit_asset':A,'gross_transfer_vectors':gross_vectors,'gross_A_out':str(gross_A_out),'gross_A_in':str(gross_A_in),
      'gross_A':str(gross_A),'intermediate_net':{k:str(v) for k,v in intermediate.items()},'dust':{k:str(v) for k,v in dust.items()},
      'executed_dex_fills':len(swaps),'unique_fill_ids':sorted(seen_fill_ids),'fee_vectors_by_payer':{p:{a:str(x) for a,x in v.items()} for p,v in fee_by_owner.items()},
      'missing_fee_rows_by_status':dict(fee_missing),'known_fee_A':str(known_fee_A),'fee_conversion_complete':all_fee_converted,
      'fee_coverage_complete':not missing,'net_A_known':str(net_A),'net_A_final':None if missing or not all_fee_converted or unknown else str(net_A),
      'classification':classification,'strict_cycle':strict,'unknown':sorted(set(unknown))}


def near_adapter(raw:dict, raw_sha:str, meta:dict|None=None) -> dict:
    """Translate a frozen detailed candidate/tx_status summary; signer is not beneficiary proof."""
    meta=meta or raw
    tx=raw.get('transaction',{})
    owner=tx.get('signer_id') or meta.get('signer_id'); transfers=[]; swaps=[]; fees=[]; declared_A=None
    for action in tx.get('actions',[]):
        call=action.get('FunctionCall',{}) if isinstance(action,dict) else {}
        try:
            args=json.loads(base64.b64decode(call.get('args','')+'==='))
            pending=[args]
            while pending:
                item=pending.pop()
                if isinstance(item,dict):
                    declared_A=item.get('token_in') or declared_A
                    pending.extend(item.values())
                elif isinstance(item,list): pending.extend(item)
                elif isinstance(item,str) and item.startswith('{'):
                    try: pending.append(json.loads(item))
                    except Exception: pass
        except Exception: pass
    outcomes=raw.get('receipts_outcome',[]); receipts={r.get('receipt_id'):r for r in raw.get('receipts',[])}
    # Establish receipt-path membership from transaction roots through each
    # successful receipt's emitted child IDs. No unrelated receipt is treated
    # as part of the signed transaction's swap route.
    roots=raw.get('transaction_outcome',{}).get('outcome',{}).get('receipt_ids',[])
    children={r.get('id'):r.get('outcome',{}).get('receipt_ids',[]) for r in outcomes}
    reachable=set(); todo=list(roots)
    while todo:
        rid=todo.pop()
        if rid in reachable: continue
        reachable.add(rid); todo.extend(children.get(rid,[]))
    owner_roots=set(); roots_for_receipt={}
    for rootid in roots:
        todo=[rootid]; seen=set()
        while todo:
            rid=todo.pop()
            if rid in seen: continue
            seen.add(rid); roots_for_receipt.setdefault(rid,set()).add(rootid); todo.extend(children.get(rid,[]))
    for ro in outcomes:
        out=ro.get('outcome',{}); executor=out.get('executor_id')
        rooted=ro.get('id') in reachable
        for line in out.get('logs',[]):
            if line.startswith('EVENT_JSON:'):
                try: ev=json.loads(line[len('EVENT_JSON:'):])
                except Exception: continue
                if ev.get('event')=='ft_transfer':
                    for x in ev.get('data',[]):
                        if x.get('old_owner_id')==owner and rooted: owner_roots.update(roots_for_receipt.get(ro.get('id'),set()))
                        for key,dirn in [('old_owner','out'),('new_owner','in')]:
                            transfers.append({'owner':x.get(key+'_id'),'asset':executor,'direction':dirn,'amount':x.get('amount')})
            if 'Swapped ' in line and rooted and not str(out.get('status','')).startswith('Failure'):
                bound=bool(owner and owner_roots.intersection(roots_for_receipt.get(ro.get('id'),set())))
                swaps.append({'id':f"{ro.get('id')}:{len(swaps)}",'owner':owner if bound else None,'executed':True,'evidence':line,'receipt_id':ro.get('id'),'receipt_receiver':receipts.get(ro.get('id'),{}).get('receiver_id'),'binding_basis':'same transaction receipt root contains signer ft_transfer' if bound else None})
        burnt=int(out.get('tokens_burnt',0) or 0)
        if burnt: fees.append({'payer':None,'asset':'yoctoNEAR','amount':str(burnt),'amount_raw':str(burnt),'status':'failed' if str(out.get('status','')).startswith('Failure') else 'success','kind':'receipt_tokens_burnt_payer_unresolved'})
    all_success=bool(outcomes) and all(not str(r.get('outcome',{}).get('status','')).startswith('Failure') for r in outcomes)
    # Rebind fills after seeing the whole rooted transfer set, so a swap log
    # that precedes the corresponding transfer log is handled correctly.
    caller_transfer=bool(owner_roots)
    for s in swaps:
        bound=bool(owner and owner_roots.intersection(roots_for_receipt.get(s.get('receipt_id'),set())))
        s['owner']=owner if bound else None
        s['binding_basis']='same transaction receipt root contains signer ft_transfer' if bound else None
    owner_A_in=sum((Decimal(t['amount']) for t in transfers if t.get('owner')==owner and t.get('asset')==declared_A and t.get('direction')=='in' and t.get('amount') is not None),Decimal(0)) if owner and declared_A else Decimal(0)
    missing=[]
    if not owner: missing.append('transaction.signer_id absent in raw transaction')
    if not caller_transfer: missing.append('no rooted receipts_outcome ft_transfer data.old_owner_id equals transaction.signer_id')
    if declared_A and owner_A_in==0: missing.append(f'no rooted ft_transfer into signer for token_in={declared_A}; no raw A recovery amount')
    if any(f.get('payer') is None for f in fees): missing.append('receipts_outcome.outcome.tokens_burnt exists but no raw payer/native balance-delta field identifies fee payer')
    missing.append('same-window DEX price absent from frozen tx_status/receipt bodies')
    return {'candidate_id':tx.get('hash') or meta.get('hash'),'owner':owner,'owner_proven':bool(owner and caller_transfer and raw.get('transaction_outcome')),'owner_basis':'signed transaction signer + rooted ft_transfer old_owner evidence' if owner and caller_transfer else 'signer without rooted caller transfer; beneficiary linkage unproven','status':'success' if all_success else 'failed',
      'profit_asset':declared_A,'transfers':transfers,'swaps':swaps,'fees':fees,'fee_coverage_complete':False,'raw_sha256':raw_sha,'raw_adapter':'near_receipt_outcomes','receipt_roots':roots,'rooted_receipt_count':len(reachable),'missing':missing}


def tron_adapter(tx:dict, raw_sha:str, receipt:dict|None=None) -> dict:
    """Conservative Tron transaction adapter; consume only included raw receipt logs."""
    raw=tx.get('raw_data',{}); owner=(raw.get('contract', [{}])[0].get('parameter',{}).get('value',{}).get('owner_address'))
    info=tx.get('ret', [{}])[0] if tx.get('ret') else {}
    # Receipt fee is authoritative when present. tx.ret is only a fallback and
    # is recorded as such; missing resource payer/usage remains unknown.
    receipt=receipt or {}; raw_receipt=receipt.get('receipt',{})
    fee=raw_receipt.get('fee')
    fee_basis='receipt.fee' if fee is not None else ('tx.ret[0].fee' if info.get('fee') is not None else 'missing_receipt_fee')
    if fee is None: fee=info.get('fee')
    transfers=[]; swaps=[]
    logrows=receipt.get('log',[]); owner_norm=('0x'+owner[-40:].lower()) if isinstance(owner,str) else None
    for i,log in enumerate(logrows):
        topics=[str(x).lower().removeprefix('0x') for x in log.get('topics',[])]
        if len(topics)>=3 and topics[0]=='ddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef':
            try:
                src='0x'+topics[1][-40:]; dst='0x'+topics[2][-40:]; amount=int(log.get('data','0'),16)
                transfers.extend([{'owner':src,'asset':log.get('address'),'direction':'out','amount':str(amount)},{'owner':dst,'asset':log.get('address'),'direction':'in','amount':str(amount)}])
            except (ValueError,TypeError): pass
        if topics and topics[0] in ('d78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822','c42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67'):
            sender=('0x'+topics[1][-40:]) if len(topics)>1 else None
            recipient=('0x'+topics[2][-40:]) if len(topics)>2 else None
            bound=owner_norm is not None and owner_norm in (sender,recipient)
            swaps.append({'id':f"{tx.get('txID')}:{i}",'owner':owner_norm if bound else None,'executed':True,'evidence':topics[0],'market':log.get('address'),'event_sender':sender,'event_recipient':recipient,'binding_basis':'caller equals raw Swap sender/recipient topic' if bound else None})
    rec_status=receipt.get('receipt',{}).get('result')
    status='success' if (rec_status=='SUCCESS' or (rec_status is None and info.get('contractRet')=='SUCCESS')) else 'failed'
    # Caller control is proven by the signed transaction's owner_address; this
    # is deliberately a caller ledger and says nothing about router profits.
    asset_net=defaultdict(Decimal)
    for t in transfers:
        if t['owner']==owner_norm: asset_net[t['asset']]+=Decimal(t['amount'])*(1 if t['direction']=='in' else -1)
    candidates=[a for a,v in asset_net.items() if v>0 and any(t['asset']==a and t['owner']==owner_norm and t['direction']=='out' for t in transfers)]
    A=sorted(candidates)[0] if len(candidates)==1 else None
    fee_payer=owner_norm if fee is not None else None
    resource_usage={k:raw_receipt.get(k) for k in ('energy_usage','origin_energy_usage','energy_usage_total','net_usage','energy_penalty_total') if k in raw_receipt}
    missing=[]
    if fee is None: missing.append(f'receipt.receipt.fee={raw_receipt.get("fee")!r} and tx.ret[0].fee={info.get("fee")!r}; raw fee unavailable')
    if not any(k in raw_receipt for k in ('fee_payer','energy_fee_payer','origin_energy_payer')): missing.append('receipt has no explicit full resource fee-payer split; origin_energy_usage/energy_usage/net_usage are usage amounts, not payer identities')
    if any(s.get('owner') is None for s in swaps): missing.append('raw Swap sender/recipient topic does not equal transaction owner_address; fill owner not bound to caller')
    if A is None: missing.append('no unique caller token contract has positive net inflow and matching caller outflow in raw Transfer topics')
    missing.extend(['raw native TRX pre/post balance delta absent','internal borrow/repay effects cannot be reconstructed from sampled transactionInfo logs','same-window token prices absent'])
    return {'candidate_id':tx.get('txID'),'owner':owner_norm,'owner_proven':owner_norm is not None,'owner_basis':'signed_transaction_owner_address; caller-accounting only','status':status,
      'profit_asset':A,'transfers':transfers,'swaps':swaps,'fees':[{'payer':fee_payer,'asset':'SUN','amount':str(fee),'status':'failed' if status!='success' else 'success','kind':'resource_fee','raw_basis':fee_basis}] if fee is not None else [],
      'fee_payer_basis':'caller_accounting transaction fee only; origin-energy/resource split is not inferred','resource_usage':resource_usage,
      'fee_coverage_complete':False,'raw_sha256':raw_sha,'raw_adapter':'tron_block_tx_receipt','missing':missing}


_B32='qpzry9x8gf2tvdw0s3jn54khce6mua7l'
def _b32_polymod(v):
    gen=[0x3b6a57b2,0x26508e6d,0x1ea119fa,0x3d4233dd,0x2a1462b3]; chk=1
    for x in v:
        top=chk>>25; chk=((chk&0x1ffffff)<<5)^x
        for i,g in enumerate(gen):
            if (top>>i)&1: chk^=g
    return chk
def _convertbits(data,frombits,tobits,pad=True):
    acc=bits=0; out=[]; maxv=(1<<tobits)-1
    for value in data:
        if value<0 or value>>frombits: raise ValueError('convertbits input out of range')
        acc=(acc<<frombits)|value; bits+=frombits
        while bits>=tobits:
            bits-=tobits; out.append((acc>>bits)&maxv)
    if pad:
        if bits: out.append((acc<<(tobits-bits))&maxv)
    elif bits>=frombits or ((acc<<(tobits-bits))&maxv): raise ValueError('invalid convertbits padding')
    return out
def _bech32_decode(addr):
    a=addr.lower(); pos=a.rfind('1')
    if pos<1 or pos+7>len(a): raise ValueError('invalid bech32')
    hrp=a[:pos]; data=[_B32.index(c) for c in a[pos+1:]]
    expanded=[ord(c)>>5 for c in hrp]+[0]+[ord(c)&31 for c in hrp]
    if _b32_polymod(expanded+data)!=1: raise ValueError('bech32 checksum mismatch')
    return hrp,bytes(_convertbits(data[:-6],5,8,False))
def _bech32_encode(hrp,payload):
    data=_convertbits(payload,8,5); exp=[ord(c)>>5 for c in hrp]+[0]+[ord(c)&31 for c in hrp]
    pm=_b32_polymod(exp+data+[0]*6)^1; chk=[(pm>>(5*(5-i)))&31 for i in range(6)]
    return hrp+'1'+''.join(_B32[x] for x in data+chk)


def injective_adapter(tx:dict, raw_sha:str) -> dict:
    """Decode real v2 spot trade arrays; v1 compatibility units are cross-checked."""
    response=tx.get('tx_response',tx); body=tx.get('tx',{}); signer=None
    signers=body.get('auth_info',{}).get('signer_infos',[])
    msgs=body.get('body',{}).get('messages',[])
    declared_actors=[]; senders=[]; grantees=[]; granters=[]; feegrant=[]; contract_targets=[]
    def visit(msg):
        if not isinstance(msg,dict): return
        for k in ('sender','grantee','granter','subaccount_id'):
            if msg.get(k):
                declared_actors.append({'field':k,'value':msg[k]})
                if k=='sender': senders.append(msg[k])
                if k=='grantee': grantees.append(msg[k])
                if k=='granter': granters.append(msg[k])
        if msg.get('@type','').endswith('MsgPrivilegedExecuteContract'):
            try:
                dat=json.loads(msg.get('data','{}'))
                args=dat.get('args',{})
                if args.get('contract'): contract_targets.append(args['contract'])
                # Decode the actual route payload as evidence for market IDs
                # and target denoms, while retaining the raw event as source.
                route=json.loads(base64.b64decode(args.get('msg','')+'===')) if args.get('msg') else {}
                stack=[route]
                while stack:
                    z=stack.pop()
                    if isinstance(z,dict):
                        if z.get('market_id') and z.get('target_denom'):
                            market_denom_map[z['market_id']]=z['target_denom']
                        stack.extend(z.values())
                    elif isinstance(z,list): stack.extend(z)
            except Exception: pass
        for child in msg.get('msgs',[]): visit(child)
    market_denom_map={}
    for msg in msgs: visit(msg)
    # Fee payer may be explicit; never infer the signer/subaccount beneficiary from message text.
    fee=body.get('auth_info',{}).get('fee',{}).get('amount',[]); payer=body.get('auth_info',{}).get('fee',{}).get('payer') or None
    fee_rows=[{'payer':payer,'asset':c.get('denom'),'amount':c.get('amount'),'status':'failed' if int(response.get('code',0) or 0)!=0 else 'success','kind':'declared_tx_fee'} for c in fee]
    transfers=[]; swaps=[]; spot_trades=[]; signer_candidates=[]
    v1_events=[e for e in response.get('events',[]) if e.get('type')=='injective.exchange.v1beta1.EventBatchSpotExecution']
    for eidx,event in enumerate(response.get('events',[])):
        attrs={str(a.get('key')):a.get('value') for a in event.get('attributes',[])}
        et=event.get('type','')
        if et in ('coin_spent','coin_received'):
            who=attrs.get('spender') if et=='coin_spent' else attrs.get('receiver')
            for coin in str(attrs.get('amount','')).split(','):
                import re
                m=re.fullmatch(r'([0-9]+)(.+)',coin)
                if m and who: transfers.append({'owner':who,'asset':m.group(2),'direction':'out' if et=='coin_spent' else 'in','amount':m.group(1)})
        # Injective emits a v1 compatibility copy beside v2; count v2 only to
        # avoid double-counting the same order/trade fill under two schemas.
        # Only v2 spot execution events: never feed derivatives to spot logic.
        if et=='injective.exchange.v2.EventBatchSpotExecution':
            try: trades=json.loads(attrs.get('trades','[]'))
            except Exception: trades=[]
            market=attrs.get('market_id'); exec_type=attrs.get('executionType')
            try: market=json.loads(market) if isinstance(market,str) and market.startswith('"') else market
            except Exception: pass
            try: exec_type=json.loads(exec_type) if isinstance(exec_type,str) and exec_type.startswith('"') else exec_type
            except Exception: pass
            v1match=None
            for v1 in v1_events:
                va={str(a.get('key')):a.get('value') for a in v1.get('attributes',[])}
                try: vt=json.loads(va.get('trades','[]'))
                except Exception: vt=[]
                try: vmarket=json.loads(va.get('market_id')) if str(va.get('market_id','')).startswith('"') else va.get('market_id')
                except Exception: vmarket=va.get('market_id')
                try: vtype=json.loads(va.get('executionType')) if str(va.get('executionType','')).startswith('"') else va.get('executionType')
                except Exception: vtype=va.get('executionType')
                if vmarket==market and vtype==exec_type and va.get('is_buy')==attrs.get('is_buy') and va.get('msg_index')==attrs.get('msg_index') and len(vt)==len(trades):
                    v1match=vt; break
            for tid,t in enumerate(trades):
                try:
                    sub=base64.b64decode(t['subaccount_id']+'==='); account=sub[:20]
                    sub_owner=_bech32_encode('inj',account)
                    # Evidence check: decoded 20-byte prefix must match a raw
                    # sender/grantee address, otherwise retain owner as unknown.
                    matched=[]
                    for a in senders+grantees+contract_targets:
                        try:
                            hrp,payload=_bech32_decode(a)
                            if hrp=='inj' and payload==account: matched.append(a)
                        except (ValueError,KeyError): pass
                    owner_proven=bool(matched)
                    q=Decimal(t['quantity']); price=Decimal(t['price']); fee_amt=Decimal(t['fee'])
                    cross={'paired_v1_event':v1match is not None}
                    if v1match is not None:
                        v1t=next((z for z in v1match if z.get('order_hash')==t.get('order_hash') and z.get('subaccount_id')==t.get('subaccount_id')),None)
                        cross['same_trade_identity']=v1t is not None
                        if v1t is not None:
                            for field in ('quantity','price','fee'):
                                a1=Decimal(str(v1t[field])); a2=Decimal(str(t[field]))
                                cross[field+'_v1_to_v2_scale']=str(a1/a2) if a2 else ('1' if a1==0 else None)
                                cross[field+'_same_observed_trade']=bool(a2==0 and a1==0 or a2!=0 and a1!=0)
                    def raw18(v):
                        z=v*Decimal(10**18)
                        return str(int(z)) if z==z.to_integral_value() else None
                    trade={'market_id':market,'subaccount_hex':sub.hex(),'owner':sub_owner if owner_proven else None,'owner_proven':owner_proven,
                           'quantity':str(q),'price':str(price),'fee':str(fee_amt),'fee_asset':'UNKNOWN_market_quote_denom','execution_type':exec_type,
                           'quantity_v2_18dp_units':raw18(q),'price_v2_18dp_units':raw18(price),'fee_v2_18dp_units':raw18(fee_amt),
                           'is_buy':attrs.get('is_buy'),'order_hash':t.get('order_hash'),'raw_v2_units':t,'v1_raw_unit_crosscheck':cross}
                    spot_trades.append(trade)
                    if exec_type in ('Market','LimitFill','LimitMatchNewOrder','LimitMatchRestingOrder') and q>0:
                        swaps.append({'id':f"{response.get('txhash')}:{eidx}:{tid}",'owner':sub_owner if owner_proven else None,'executed':True,
                                      'evidence':json.dumps(trade,sort_keys=True),'market_id':market})
                    if owner_proven: signer_candidates.append(sub_owner)
                except (KeyError,ValueError,TypeError): continue
    # Expose account mapping only when the same raw transaction has a sender
    # or grantee whose checked Inj bech32 payload equals the subaccount prefix.
    owner=signer_candidates[0] if signer_candidates and len(set(signer_candidates))==1 else None
    proven=bool(owner and all(x.get('owner_proven') for x in spot_trades if x.get('owner')==owner))
    status='success' if int(response.get('code',0) or 0)==0 else 'failed'
    # Coin-spent fee entries are already in event gross; mark only exact
    # payer+denom+amount matches, preventing second subtraction.
    explicit_fee_payer=body.get('auth_info',{}).get('fee',{}).get('payer') or None
    fee_payer=explicit_fee_payer
    for fr in fee_rows:
        matched_rows=[]
        for tr in transfers:
            if tr['direction']=='out' and tr['asset']==fr['asset'] and tr['amount']==str(fr['amount']) and (fee_payer is None or tr['owner']==fee_payer): matched_rows.append(tr)
        if fee_payer is None and len(matched_rows)==1:
            fee_payer=matched_rows[0]['owner']; fr['payer_basis']='unique raw coin_spent exact denom+amount match to auth_info.fee'
        elif fee_payer is not None: fr['payer_basis']='auth_info.fee.payer raw field'
        fr['payer']=fee_payer
        if len(matched_rows)==1: matched_rows[0]['is_fee']=True
    actor_flow=defaultdict(lambda:[Decimal(0),Decimal(0)])
    for tr in transfers:
        if tr.get('owner')==owner: actor_flow[tr['asset']][0 if tr['direction']=='out' else 1]+=Decimal(tr['amount'])
    positive_assets=[a for a,v in actor_flow.items() if v[1]>v[0] and v[0]>0]
    profit_asset=positive_assets[0] if len(positive_assets)==1 else None
    missing=[]
    if not proven: missing.append('trade.subaccount_id first 20 bytes does not match any valid raw sender/grantee/privileged target; specific control mapping absent')
    if profit_asset is None: missing.append('raw coin_spent/coin_received for mapped subaccount has no unique positive-net asset with same-asset gross outflow')
    if any(not t.get('v1_raw_unit_crosscheck',{}).get('same_trade_identity') for t in spot_trades): missing.append('v2 trades row lacks exact v1 event match by order_hash + subaccount_id; raw-unit scale not cross-checked')
    missing.append('market_id base/quote asset pair not present in frozen transaction event; route only provides target denom where available')
    if any(fr.get('payer') is None for fr in fee_rows): missing.append('tx.auth_info.fee.payer empty and no unique raw coin_spent exact denom+amount match; signer_infos lacks universal signer account, fee.granter is reported separately')
    missing.extend(['same-window DEX price absent','complete success+failure fee census absent'])
    return {'candidate_id':response.get('txhash') or tx.get('txhash'),'owner':owner,'owner_proven':proven,'owner_basis':'subaccount first 20 bytes -> Inj bech32; checked against raw sender/grantee/MsgPrivilegedExecuteContract target' if proven else None,'status':status,
      'profit_asset':profit_asset,'transfers':transfers,'swaps':swaps,'spot_trades':spot_trades,'fees':fee_rows,'fee_payer_explicit':explicit_fee_payer,'fee_payer_resolved':fee_payer,'fee_payer_basis':sorted(set(fr.get('payer_basis','unresolved') for fr in fee_rows)),'fee_granter_explicit':body.get('auth_info',{}).get('fee',{}).get('granter') or None,'authz_senders':senders,'authz_grantees':grantees,'authz_granters':granters,'privileged_contract_targets':contract_targets,'market_denom_map':market_denom_map,'feegrant_granters':feegrant,'fee_coverage_complete':False,'raw_sha256':raw_sha,'raw_adapter':'injective_tx_response',
      'declared_actors':declared_actors,'missing':missing}


def sha256(path:Path)->str:
    h=hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''): h.update(b)
    return h.hexdigest()


def selftest():
    def base(): return {'candidate_id':'synthetic','owner':'alice','owner_proven':True,'status':'success','profit_asset':'A','dust':{'B':'0.0001'},'fee_coverage_complete':True,
       'transfers':[{'owner':'alice','asset':'A','direction':'out','amount':'10'},{'owner':'alice','asset':'A','direction':'in','amount':'11'}],
       'swaps':[{'id':'x','executed':True,'owner':'alice','evidence':'fill1'},{'id':'y','executed':True,'owner':'alice','evidence':'fill2'}], 'fees':[]}
    cases={}
    c=base(); c['transfers']=[{'owner':'alice','asset':'A','direction':'in','amount':'11'}]; cases['grant_without_A_out']=not closure(c)['strict_cycle']
    c=base(); c['transfers'].append({'owner':'alice','asset':'B','direction':'out','amount':'2'}); cases['inventory_loss_B']=not closure(c)['strict_cycle']
    c=base(); c['fees']=[{'payer':'alice','asset':'A','amount':'1','status':'success','included_in_native_net':True}]; cases['no_fee_double_deduction']=closure(c)['known_fee_A']=='0'
    c=base(); c['fees']=[{'payer':'bob','asset':'A','amount':'7','status':'failed'}]; cases['failed_fee_other_payer']=closure(c)['known_fee_A']=='0'
    c=base(); c['fees']=[{'payer':'alice','asset':'A','amount':'7','status':'failed'}]; cases['failed_fee_same_payer_counted']=closure(c)['known_fee_A']=='7'
    c=base(); c['owner_proven']=False; cases['unknown_owner_blocks']=not closure(c)['strict_cycle']
    c=base(); c['swaps']=[{'id':'same','owner':'bob','executed':True,'evidence':'s1'},{'id':'same','owner':'bob','executed':True,'evidence':'s2'}]; cases['duplicate_foreign_owner_fill_blocks']=not closure(c)['strict_cycle']
    c=base(); c['swaps']=[{'id':'x','owner':'bob','executed':True,'evidence':'s1'},{'id':'y','owner':'bob','executed':True,'evidence':'s2'}]; cases['different_foreign_owner_fills_block']=not closure(c)['strict_cycle']
    c=base(); c['status']='failed'; cases['failed_tx_fake_swaps_block']=not closure(c)['strict_cycle']
    c=base(); c['transfers'].append({'owner':'alice','asset':'A','direction':'out','amount':'1','is_fee':True}); c['fees']=[{'payer':'alice','asset':'A','amount':'1','status':'success'}]; cases['fee_excluded_from_gross_then_debited_once']=closure(c)['gross_A']=='1' and closure(c)['known_fee_A']=='1' and closure(c)['net_A_known']=='0'
    c=base(); c['swaps'][0]['id']=None; cases['missing_fill_id_blocks']=not closure(c)['strict_cycle']
    c=base(); cases['positive_control_flips']=closure(c)['strict_cycle']
    # A live caller-accounting adapter flips positive only with actual caller
    # transfer logs and two distinct rooted successful fill records.
    tx={'txID':'positive','raw_data':{'contract':[{'parameter':{'value':{'owner_address':'41'+'11'*20}}}]},'ret':[{'contractRet':'SUCCESS'}]}
    rec={'receipt':{'result':'SUCCESS','fee':1},'log':[
      {'address':'aa','topics':['ddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef','0'*24+'11'*20,'0'*64],'data':'0xa'},
      {'address':'aa','topics':['ddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef','0'*64,'0'*24+'11'*20],'data':'0xb'},
      {'address':'pool','topics':['d78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822','0'*24+'11'*20,'0'*64]},
      {'address':'pool','topics':['c42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67','0'*64,'0'*24+'11'*20]} ]}
    ta=tron_adapter(tx,'synthetic',rec); cases['tron_caller_positive_control_has_real_receipt_fee_and_fills']=closure({**ta,'fee_coverage_complete':True})['strict_cycle']
    sub=base64.b64encode(bytes.fromhex('11'*20+'00'*12)).decode()
    def inj_candidate(contract):
        data=json.dumps({'args':{'contract':contract,'msg':base64.b64encode(b'{}').decode()}})
        obj={'tx':{'body':{'messages':[{'@type':'/injective.exchange.v2.MsgPrivilegedExecuteContract','data':data}],'auth_info':{'fee':{}}}},'tx_response':{'txhash':'i','code':0,'events':[{'type':'injective.exchange.v2.EventBatchSpotExecution','attributes':[{'key':'executionType','value':'"Market"'},{'key':'is_buy','value':'false'},{'key':'market_id','value':'"m"'},{'key':'trades','value':json.dumps([{'quantity':'1','price':'1','fee':'0','subaccount_id':sub}])}]}]}}
        return injective_adapter(obj,'synthetic')
    mapped=_bech32_encode('inj',bytes.fromhex('11'*20))
    cases['injective_raw_subaccount_owner_mapping_flips_true']=inj_candidate(mapped)['owner_proven']
    cases['injective_wrong_contract_does_not_prove_subaccount_owner']=not inj_candidate(_bech32_encode('inj',bytes.fromhex('22'*20)))['owner_proven']
    out={'synthetic_only':True,'cases':cases,'pass':all(cases.values())}; print(json.dumps(out,sort_keys=True)); return all(cases.values())


def main():
    p=argparse.ArgumentParser(); p.add_argument('--selftest',action='store_true'); a=p.parse_args()
    if a.selftest: raise SystemExit(0 if selftest() else 1)
    p.error('offline raw adapters are imported by n016_build.py; use --selftest for the synthetic gate')
if __name__=='__main__': main()
