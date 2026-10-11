#!/usr/bin/env python3
"""Offline integrity/schema spot-check for N-D raw evidence. Makes no network calls."""
import argparse, gzip, hashlib, json
from pathlib import Path

MAX_RESPONSE=8*1024*1024
FACTORIES={'uniswap_v3':'0xf0db7b58379503491d857db50ac9ece64c653918','hyperswap_v3':'0xb1c0fa0b789320044a6f623cfe5ebda9562602e3'}

def read_raw(path):
    p=Path(path); stored=p.read_bytes()
    data=gzip.decompress(stored) if p.suffix=='.gz' else stored
    if len(data)>MAX_RESPONSE: raise ValueError(f"single raw exceeds 8MiB: {p}")
    return stored,data

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--data-dir',required=True);ap.add_argument('--output');args=ap.parse_args()
    root=Path(args.data_dir); manifest=root/'manifest.jsonl'
    entries=[json.loads(line) for line in manifest.read_text().splitlines() if line.strip()]
    verified=[]; failures=[]; selected={};pool_rows={};pool_factory_rows=[]
    for row in entries:
        path=row.get('raw_path')
        if not path: continue
        try:
            stored,data=read_raw(path)
            raw_sha=hashlib.sha256(data).hexdigest(); stored_sha=hashlib.sha256(stored).hexdigest()
            if len(data)!=row['response_bytes'] or raw_sha!=row['response_sha256']:
                raise ValueError('raw length/SHA mismatch')
            if row.get('stored_sha256') not in (None,'UNKNOWN',stored_sha): raise ValueError('stored SHA mismatch')
            response=json.loads(data)
            verified.append(row)
            typ=row.get('request',{}).get('type'); method=row.get('request',{}).get('method');params=row.get('request',{}).get('params',[])
            if typ=='spotMeta' and row.get('status')==200: selected['spot_meta']=(row,response)
            if typ=='l2Book' and row.get('status')==200:
                if response.get('coin')=='@209': selected['l2_book_209']=(row,response)
                selected.setdefault('l2_book',(row,response))
            if method=='eth_chainId' and row.get('status')==200: selected['chain_id']=(row,response)
            if method=='eth_call':
                call=row.get('request',{}).get('params',[{}])[0]
                selector=call.get('data','').lower()[:10]
                for venue,address in FACTORIES.items():
                    if call.get('to','').lower()==address and call.get('data','').lower().startswith('0x1698ee82'): selected.setdefault(venue,(row,response))
                if selector=='0x1698ee82' and response.get('result') and int(response['result'],16): pool_factory_rows.append((row,response,call))
                for sel,name in [('0x','pool_code'),('0x0dfe1681','pool_token0'),('0xd21220a7','pool_token1'),('0xddca3f43','pool_fee'),('0x3850c7bd','pool_slot0'),('0x1a686502','pool_liquidity'),('0x313ce567','token_decimals')]:
                    if selector==sel and call.get('to','').lower() not in FACTORIES.values(): pool_rows.setdefault(call.get('to','').lower(),{})[name]=(row,response)
                if call.get('to','').lower()=='0x03a918028f22d9e1473b7959c927ad7425a45c7c' and selector=='0xbd21704a': selected.setdefault('hyperswap_quoter',(row,response))
            if method=='eth_getCode' and params:
                code_addr=params[0].lower()
                pool_rows.setdefault(code_addr,{})['pool_code']=(row,response)
            if method=='eth_getLogs' and row.get('request',{}).get('params',[{}])[0].get('address','').lower()=='0x3333333333333333333333333333333333333333': selected['corewriter_logs']=(row,response)
        except Exception as e: failures.append({'path':path,'error':str(e)})
    summaries={}
    if 'chain_id' in selected: summaries['chain_id']={'raw_sha256':selected['chain_id'][0]['response_sha256'],'value':int(selected['chain_id'][1]['result'],16)}
    if 'spot_meta' in selected:
        meta=selected['spot_meta'][1]
        overlap=[]
        for market in meta.get('universe',[]):
            ids=market.get('tokens',[])
            if len(ids)!=2 or max(ids)>=len(meta.get('tokens',[])): continue
            ts=[meta['tokens'][i] for i in ids]
            if len(ts)==2 and all((t.get('evmContract') or {}).get('address') for t in ts): overlap.append({'market':market.get('name'),'tokens':[{'name':t.get('name'),'address':t['evmContract']['address'],'weiDecimals':t.get('weiDecimals'),'evm_extra_wei_decimals':t['evmContract'].get('evm_extra_wei_decimals')} for t in ts]})
        summaries['spot_meta']={'raw_sha256':selected['spot_meta'][0]['response_sha256'],'tokens':len(meta.get('tokens',[])),'markets':len(meta.get('universe',[])),'overlap_market_count':len(overlap),'first_3':overlap[:3]}
    if 'l2_book' in selected:
        row,book=selected['l2_book']; levels=book.get('levels',[[],[]]); side_results={}
        for side,rows in zip(('bids','asks'),levels):
            out={}
            for amount in (200,300):
                rem=float(amount); base=quote=0.0
                for level in rows:
                    px=float(level['px']); usd=px*float(level['sz']); take=min(rem,usd)
                    quote+=take;base+=take/px;rem-=take
                    if rem<=1e-9:break
                out[str(amount)]={'requested_quote_units':amount,'filled_quote_units':quote,'base_amount':base,'vwap_quote_units_per_base':quote/base if base else None,'full':rem<=1e-9}
                side_results[side]=out
        summaries['l2_book']={'raw_sha256':row['response_sha256'],'coin':book.get('coin'),'time_ms':book.get('time'),'best_bid':levels[0][0] if levels[0] else None,'best_ask':levels[1][0] if levels[1] else None,'fixed_quote_unit_depth':side_results,'usd_conversion':'UNKNOWN: no observed quote-token/USD pair or allowed independent USD oracle'}
    if 'l2_book_209' in selected:
        row,book=selected['l2_book_209'];levels=book.get('levels',[[],[]]);depth={}
        for side,rows in zip(('bids','asks'),levels):
            out={}
            for target in (200,300):
                rem=target;base=quote=0.0
                for level in rows:
                    px=float(level['px']);size=float(level['sz']);take=min(rem,px*size);quote+=take;base+=take/px;rem-=take
                    if rem<=1e-9:break
                out[str(target)]={'filled_quote_units':quote,'filled_base':base,'unfilled_quote_units':max(0,rem),'vwap_quote_units_per_base':quote/base if base else 'UNKNOWN','full_depth':rem<=1e-9}
            depth[side]=out
        summaries['l2_book_209']={'raw_sha256':row['response_sha256'],'coin':book.get('coin'),'time_ms':book.get('time'),'best_bid':levels[0][0] if levels[0] else None,'best_ask':levels[1][0] if levels[1] else None,'depth_quote_token_units':depth,'usd_conversion':'UNKNOWN: USDT0/USD parity was not observed'}
    for venue in FACTORIES:
        if venue in selected:
            row,response=selected[venue]; result=response.get('result','')
            summaries[venue+'_factory_call']={'raw_sha256':row['response_sha256'],'to':row['request']['params'][0]['to'],'selector':row['request']['params'][0]['data'][:10],'result':result,'zero_address':bool(result and int(result,16)==0)}
    if pool_factory_rows and 'spot_meta' in selected:
        meta=selected['spot_meta'][1]
        if isinstance(meta,list): meta=meta[0] if meta and isinstance(meta[0],dict) else {'universe':meta[0],'tokens':meta[1]}
        row,response,call=pool_factory_rows[-1];data=call['data'];a='0x'+data[10+24:10+64].lower();b='0x'+data[10+64+24:10+128].lower();pool='0x'+response['result'][-40:].lower();fee=int(data[-64:],16)
        mapping=[]
        for market in meta.get('universe',[]):
            ids=market.get('tokens',[])
            if len(ids)!=2 or max(ids)>=len(meta.get('tokens',[])):continue
            ts=[meta['tokens'][i] for i in ids];addrs=[(t.get('evmContract') or {}).get('address','').lower() for t in ts]
            if set(addrs)=={a,b}:mapping.append({'core_market':market.get('name'),'assets':[{'name':t.get('name'),'address':(t.get('evmContract') or {}).get('address'),'weiDecimals':t.get('weiDecimals'),'evm_extra_wei_decimals':(t.get('evmContract') or {}).get('evm_extra_wei_decimals')} for t in ts]})
        evidence={'pool_address':pool,'factory':call.get('to'),'factory_getPool_fee_units':fee,'token_arguments':[a,b],'spot_meta_address_matches':mapping,'factory_response_sha256':row['response_sha256']}
        fields=pool_rows.get(pool,{})
        for name,(pr,po) in fields.items():
            value=po.get('result');evidence[name]={'raw_sha256':pr['response_sha256'],'status':pr.get('status'),'value':value}
            if name=='pool_code':
                evidence[name]['code_bytes']=(len(value)-2)//2 if isinstance(value,str) and value.startswith('0x') else 'UNKNOWN'
                evidence[name]['value']='OMITTED: verified raw bytecode retained in external data_dir'
            if name=='pool_liquidity' and isinstance(value,str) and value.startswith('0x'):evidence[name]['decoded']=str(int(value,16))
            if name=='pool_fee' and isinstance(value,str) and value.startswith('0x'):evidence[name]['decoded']=int(value,16)
            if name=='token_decimals' and isinstance(value,str) and value.startswith('0x'):evidence[name]['decoded']=int(value,16)
            if name=='pool_slot0' and isinstance(value,str) and value.startswith('0x') and len(value)>=2+7*64:
                words=[value[2+i:2+i+64] for i in range(0,7*64,64)];tick=int(words[1],16)&((1<<24)-1);tick=tick-(1<<24) if tick&(1<<23) else tick
                evidence[name]['decoded']={'sqrt_price_x96':str(int(words[0],16)),'tick':tick,'observation_cardinality':int(words[3],16),'unlocked':bool(int(words[6],16))}
        if 'hyperswap_quoter' in selected:
            qr,qo=selected['hyperswap_quoter'];evidence['quoter']={'raw_sha256':qr['response_sha256'],'status':qr.get('status'),'error':qo.get('error')}
        mapped_assets={asset['address'].lower():asset for hit in mapping for asset in hit['assets']}
        evidence['mapped_token_decimals']={}
        for address,asset in mapped_assets.items():
            decimals=pool_rows.get(address,{}).get('token_decimals')
            if decimals:
                dr,do=decimals;value=do.get('result');chain_decimals=int(value,16) if isinstance(value,str) and value.startswith('0x') else 'UNKNOWN'
                formula=asset.get('weiDecimals')+asset.get('evm_extra_wei_decimals') if isinstance(asset.get('weiDecimals'),int) and isinstance(asset.get('evm_extra_wei_decimals'),int) else 'UNKNOWN'
                evidence['mapped_token_decimals'][asset['name']]={'raw_sha256':dr['response_sha256'],'chain_decimals':chain_decimals,'spot_meta_formula_decimals':formula,'match':chain_decimals==formula}
        summaries['verified_live_pool_probe']=evidence
    if 'corewriter_logs' in selected:
        row,response=selected['corewriter_logs']; summaries['corewriter_logs']={'raw_sha256':row['response_sha256'],'jsonrpc_error':response.get('error'),'log_count':len(response.get('result',[])) if response.get('result') is not None else 'UNKNOWN'}
    result={'manifest_entries':len(entries),'raw_responses_verified':len(verified),'integrity_failures':failures,'spot_checks':summaries}
    rendered=json.dumps(result,indent=2,sort_keys=True)+'\n'
    if args.output: Path(args.output).write_text(rendered)
    print(rendered,end='')
    if failures: raise SystemExit(1)

if __name__=='__main__': main()
