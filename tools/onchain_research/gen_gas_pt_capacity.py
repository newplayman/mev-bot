#!/usr/bin/env python3
"""Bounded exact-block PT size capacity probes; raw-backed, fail closed."""
from __future__ import annotations
import argparse, base64, datetime as dt, fcntl, hashlib, json, os, pathlib, time, urllib.error, urllib.request
from typing import Any

DATA=pathlib.Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/gas_pt_capacity')
MATRIX=pathlib.Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/gaq_pt_route/out/repair-out/route_matrix.json')
BASE=pathlib.Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/gaq2_historical_cash_quote/out/final-repair-out')
BUDGET=pathlib.Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/ga-key2-budget/journal.jsonl')
ROUTER='0x263833d47eA3fA4a30f269323aba6a107f9eB14C'; PT='0xeCfaFdC7741323a945A163ed068B5a3C43483957'; SY='0x9487bd5a3b16ecb5f3184453e3ee75b800141648'; REUSD='0x5086bf358635b81d8c47c66d1c8b9e567db70c72'
WAD=10**18; PREFIX='gaq-pt-route-capacity-'; RUN=PREFIX+dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%S')
COST={'eth_call':26}; MAX_PER_BLOCK=12; STAGE_CU=12000; STAGE_RPC=120

def sha(b:bytes)->str:return hashlib.sha256(b).hexdigest()
def file_sha(p:pathlib.Path)->str:return sha(p.read_bytes())
def word(n:int)->str:return f'{n:064x}'
def addrword(a:str)->str:return a.lower().removeprefix('0x').rjust(64,'0')
def selector(s:str)->str:
    from eth_utils import keccak
    return '0x'+keccak(text=s)[:4].hex()
def write_json(p:pathlib.Path,x:Any):p.write_text(json.dumps(x,indent=2,sort_keys=True)+'\n')
def files_sha(root:pathlib.Path)->dict[str,str]:return {str(p.relative_to(root)):file_sha(p) for p in sorted(root.rglob('*')) if p.is_file()}
def product_files(root:pathlib.Path)->dict[str,str]:
    names=('input_bindings.json','rpc_ledger.jsonl','capacity.json','stdout.json')
    result={n:file_sha(root/n) for n in names if (root/n).is_file()}
    if (root/'rpc_raw').exists():result.update({f'rpc_raw/{p.name}':file_sha(p) for p in sorted((root/'rpc_raw').glob('*')) if p.is_file()})
    return result
def raw_answer(row:dict)->dict:
    req=(BASE/row['raw_request_file']).read_bytes(); resp=(BASE/row['raw_response_file']).read_bytes()
    if sha(req)!=row['request_body_sha256'] or sha(resp)!=row['response_body_sha256']:raise ValueError('base raw SHA mismatch')
    q=json.loads(req); a=json.loads(resp)
    if q.get('id')!=row['request_id'] or a.get('id')!=q.get('id') or q.get('method')!=row['method'] or q.get('params')!=row['params']:raise ValueError('base raw id/method/params mismatch')
    return a

def selected_inputs()->tuple[list[dict],dict]:
    m=json.loads(MATRIX.read_text()); q=json.loads((BASE/'quotes.json').read_text()); led=[json.loads(x) for x in (BASE/'rpc_ledger.jsonl').read_text().splitlines() if x.strip()]
    if len(q['blocks'])!=2:raise ValueError('expected exactly two frozen quote blocks')
    byid={r['request_id']:r for r in led}; chosen=[]
    for block in (25829908,25829917):
        matches=[r for r in m['rows'] if int(r['block_number'])==block and r.get('market_address') and r['pt_address'].lower()==PT.lower()]
        if not matches:raise ValueError('frozen matrix state absent')
        state=matches[0]; b=next(x for x in q['blocks'] if int(x['block_number'])==block)
        if b['block_hash']!=state['block_hash'] or b['pt_decimals']!=6 or b['token_decimals']['PT']!=6:raise ValueError('historical block or PT decimals raw binding absent')
        smoke=b['smoke_quote']; sr=byid.get(smoke.get('request_id'))
        if not sr:raise ValueError('one-PT smoke raw request missing')
        ans=raw_answer(sr); data=sr['params'][0]['data']; sel=selector('swapExactPtForSyStatic(address,uint256)')
        if sr['method']!='eth_call' or int(sr['params'][-1],16)!=block or sr['params'][0]['to'].lower()!=ROUTER.lower() or data[:10].lower()!=sel.lower() or data[10:74].lower()!=addrword(state['market_address']) or int(data[74:138],16)!=1_000_000 or 'error' in ans:raise ValueError('one-PT smoke not rebuilt from successful exact-block raw')
        w=ans.get('result','');
        if len(w)!=2+4*64 or int(w[2:66],16)<=0:raise ValueError('smoke output malformed')
        failures=[]
        for x in b['pt_to_sy_quotes']:
            amount=int(x['amount_in_raw']); r=byid.get(x['request_id'])
            if not r:raise ValueError('old failed-size raw missing')
            a=raw_answer(r)
            d=r['params'][0].get('data','')
            if r['method']!='eth_call' or int(r['params'][-1],16)!=block or r['params'][0].get('to','').lower()!=ROUTER.lower() or d[:10].lower()!=selector('swapExactPtForSyStatic(address,uint256)').lower() or d[10:74].lower()!=addrword(state['market_address']) or int(d[74:138],16)!=amount:raise ValueError('historical failed-size raw calldata/block mismatch')
            if 'error' not in a or a['error'].get('code')!=3:raise ValueError('expected raw failed-size counterexample absent')
            failures.append(amount)
        upper=min(x for x in failures if x>1_000_000)
        chosen.append({'state':state,'quote':b,'lower':1_000_000,'upper_fail':upper,'known_sizes':[1_000_000]+failures})
    return chosen,{'matrix_sha256':file_sha(MATRIX),'route_input_files_sha256':files_sha(MATRIX.parent),'base_files_sha256':files_sha(BASE),'base_manifest_sha256':file_sha(BASE/'manifest.json'),'base_quotes_sha256':file_sha(BASE/'quotes.json'),'base_ledger_sha256':file_sha(BASE/'rpc_ledger.jsonl'),'base_official_core_sha256':file_sha(BASE/'IPActionMarketCoreStatic.sol'),'base_official_sy_sha256':file_sha(BASE/'IStandardizedYield.sol')}

def cost_rows(rows:list[dict])->tuple[int,int,int]:
    stage=[r for r in rows if str(r.get('run','')).startswith(PREFIX)]; return sum(int(x.get('cu_reserved',0)) for x in stage),len(stage),sum(int(x.get('cu_reserved',0)) for x in rows)
def reserve_request(block:int,amount:int,n:int,params:list)->tuple[bytes,dict]:
    rid=f'{RUN}-{block}-{n:02d}'; req={'jsonrpc':'2.0','id':rid,'method':'eth_call','params':params}; payload=json.dumps(req,separators=(',',':')).encode()
    with BUDGET.open('a+') as f:
        fcntl.flock(f.fileno(),fcntl.LOCK_EX);f.seek(0);rows=[json.loads(x) for x in f if x.strip()];used,rpc,total=cost_rows(rows)
        if total+26>800000 or used+26>12000 or rpc+1>120:raise RuntimeError('CAPACITY_BUDGET_STOP')
        gaq_cu=sum(int(x.get('cu_reserved',0)) for x in rows if str(x.get('run','')).startswith('gaq-pt-route-'))
        gaq_rpc=sum(1 for x in rows if str(x.get('run','')).startswith('gaq-pt-route-'))
        if gaq_cu+26>50000 or gaq_rpc+1>1000:raise RuntimeError('GAQ_SERIES_BUDGET_STOP')
        if any(x.get('request_id')==rid for x in rows):raise RuntimeError('REQUEST_ID_COLLISION')
        stamps=[x.get('dispatch_utc') or x.get('utc') for x in rows if x.get('dispatch_utc') or x.get('utc')]
        if stamps:
            age=(dt.datetime.now(dt.timezone.utc)-dt.datetime.fromisoformat(stamps[-1].replace('Z','+00:00'))).total_seconds()
            if age<1:time.sleep(1-age)
        stamp=dt.datetime.now(dt.timezone.utc).isoformat();row={'utc':stamp,'dispatch_utc':stamp,'run':RUN,'request_id':rid,'method':'eth_call','params':params,'request_body_sha256':sha(payload),'cu_reserved':26,'cumulative_cu_reserved':total+26}
        f.seek(0,os.SEEK_END);f.write(json.dumps(row)+'\n');f.flush();os.fsync(f.fileno());fcntl.flock(f.fileno(),fcntl.LOCK_UN)
    return payload,row

def rpc_call(block:int,amount:int,n:int,params:list)->dict:
    raw=os.environ.get('STATE_RPC_URL','')
    if not raw:raise RuntimeError('STATE_RPC_URL_MISSING')
    secret=raw.rstrip('/').rsplit('/',1)[-1];provider=os.environ.get('GA_RPC_PROVIDER','alchemy').lower()
    if provider=='alchemy':url=os.environ.get('GA_RPC_ENDPOINT','https://eth-mainnet.g.alchemy.com/v2').rstrip('/')+'/'+secret
    elif provider=='custom':
        url=os.environ.get('GA_RPC_ENDPOINT','')
        if not url.startswith(('https://','http://')):raise RuntimeError('CUSTOM_RPC_ENDPOINT_MISSING')
    else:raise RuntimeError('RPC_PROVIDER_NOT_ALLOWED')
    payload,res=reserve_request(block,amount,n,params); body=b'';status=None;err=None
    try:
        with urllib.request.urlopen(urllib.request.Request(url,data=payload,headers={'content-type':'application/json'},method='POST'),timeout=20) as response:status=response.status;body=response.read()
    except urllib.error.HTTPError as e:status=e.code;body=e.read();err='HTTP_ERROR'
    except Exception as e:err=type(e).__name__
    if secret and secret.encode() in body:body=b'';err='SECRET_BODY_UNVERIFIABLE'
    try:obj=json.loads(body) if body else {}
    except Exception:obj={}
    if status==429 or b'rate limit' in body.lower() or b'too many requests' in body.lower():raise RuntimeError('RATE_LIMIT_STOP')
    if not body or obj.get('id')!=res['request_id']:raise RuntimeError('RAW_RESPONSE_UNVERIFIABLE')
    rawdir=DATA/'rpc_raw';rawdir.mkdir(parents=True,exist_ok=True);name=res['request_id']
    (rawdir/(name+'.request')).write_bytes(payload);(rawdir/(name+'.response')).write_bytes(body)
    row={'request_id':name,'reservation_id':name,'method':'eth_call','params':params,'http_status':status,'response_id':obj.get('id'),'request_body_sha256':sha(payload),'response_body_sha256':sha(body),'raw_request_file':f'rpc_raw/{name}.request','raw_response_file':f'rpc_raw/{name}.response','cu_reserved':26,'endpoint':'https://eth-mainnet.g.alchemy.com/v2/***' if 'eth-mainnet.g.alchemy.com' in url else 'custom://***'}
    with (DATA/'rpc_ledger.jsonl').open('a') as f:f.write(json.dumps(row)+'\n');f.flush();os.fsync(f.fileno())
    if obj.get('error'):
        error=obj['error']
        if error.get('code')==3 and 'revert' in str(error.get('message','')).lower():return {'kind':'revert','error':error,'row':row}
        raise RuntimeError('RPC_ERROR_UNKNOWN; raw response retained')
    if not isinstance(obj.get('result'),str):raise RuntimeError('RPC_RESULT_UNKNOWN; raw response retained')
    return {'kind':'success','result':obj.get('result'),'row':row}

def max_shares_for_pt(state:dict,pt:int)->dict:
    # Morpho Blue exact accrued-share conversion and liquidation seizure rounding.
    s=state['accrued_state']; pos=int(state['debt_shares_raw']);assets=int(s['accrued_total_borrow_assets_raw']);shares=int(s['market_total_borrow_shares_raw']);coll=int(state['collateral_raw']);price=int(state['oracle_price_raw']);lltv=int(state['lltv_wad'])
    witness=(pos*(assets+1)+shares+10**6-1)//(shares+10**6)
    if witness!=int(state['debt_assets_raw']):raise ValueError('accrued position debt witness mismatch')
    cursor=3*WAD//10;lif=min(115*WAD//100,WAD*WAD//(WAD-((cursor*(WAD-lltv))//WAD)))
    def seize(n):
        down=n*(assets+1)//(shares+10**6)
        return (down*lif//WAD)*(10**36)//price
    lo,hi=0,pos
    while lo<hi:
        mid=(lo+hi+1)//2
        if seize(mid)<=min(pt,coll):lo=mid
        else:hi=mid-1
    chosen_seize=seize(lo);up=min(pos,lo+1)
    return {'max_repaid_shares_raw':str(lo),'assets_up_raw':str((lo*(assets+1)+shares+10**6-1)//(shares+10**6)),'seized_pt_raw':str(chosen_seize),'next_share_seized_pt_raw':str(seize(up)),'share_rounding_checked':True,'position_shares_raw':str(pos),'collateral_raw':str(coll),'within_collateral':chosen_seize<=coll}

def run()->dict:
    DATA.mkdir(parents=True,exist_ok=True)
    if (DATA/'rpc_ledger.jsonl').exists():raise RuntimeError('OUTPUT_EXISTS; use offline audit/rebuild')
    chosen,bindings=selected_inputs();(DATA/'input_bindings.json').write_text(json.dumps(bindings,indent=2,sort_keys=True)+'\n')
    sel=selector('swapExactPtForSyStatic(address,uint256)');prev=selector('previewRedeem(address,uint256)');blocks=[]
    for item in chosen:
        state=item['state'];block=int(state['block_number']);low=item['lower'];high=item['upper_fail'];known=set(item['known_sizes']);probes=[];n=1
        while high-low>1 and len(probes)<MAX_PER_BLOCK:
            mid=(low+high)//2
            if mid in known:
                # Move only to an unobserved integer; never repeat any recorded size.
                candidates=[x for x in range(low+1,high) if x not in known]
                if not candidates:break
                mid=candidates[(len(candidates)-1)//2]
            calldata=sel+addrword(state['market_address'])+word(mid)
            ans=rpc_call(block,mid,n,[{'to':ROUTER,'data':calldata},hex(block)]);n+=1
            probes.append({'amount_in_raw':str(mid),'request_id':ans['row']['request_id'],'status':'PROVEN_VIEW_QUOTE' if ans['kind']=='success' else 'UNKNOWN_REVERT','revert_selector':('0x'+ans['error'].get('data','')[2:10] if ans['kind']=='revert' and isinstance(ans['error'].get('data'),str) and len(ans['error'].get('data',''))>=10 else 'UNKNOWN'),'response_kind':ans['kind']})
            known.add(mid)
            if ans['kind']=='success':low=mid
            else:high=mid
        # Current endpoints are evidence-backed; quote interval is bounded by observations, not extrapolated.
        lowrow=None
        for p in probes:
            if int(p['amount_in_raw'])==low:lowrow=p
        if lowrow is None:
            old=next(x for x in item['quote']['pt_to_sy_quotes'] if int(x['amount_in_raw'])==item['upper_fail'])
            highrow=old
        else:highrow=None
        preview=None
        if low>1_000_000:
            p=next(x for x in probes if int(x['amount_in_raw'])==low); req=json.loads((DATA/p['request_file']).read_bytes()) if p.get('request_file') else None
            if req is None:
                lrow=next(json.loads(x) for x in (DATA/'rpc_ledger.jsonl').read_text().splitlines() if json.loads(x)['request_id']==p['request_id'])
                lreq=json.loads((DATA/lrow['raw_request_file']).read_bytes());lresp=json.loads((DATA/lrow['raw_response_file']).read_bytes());syout=int(lresp['result'][2:66],16)
                pdata=prev+addrword(REUSD)+word(syout);ans=rpc_call(block,syout,MAX_PER_BLOCK+1,[{'to':SY,'data':pdata},hex(block)])
                preview={'method':'IStandardizedYield.previewRedeem(address,uint256)','input_sy_raw':str(syout),'request_id':ans['row']['request_id'],'status':'PROVEN_VIEW_QUOTE' if ans['kind']=='success' and isinstance(ans.get('result'),str) and len(ans['result'])==66 else 'UNKNOWN','reusd_raw':str(int(ans['result'],16)) if ans['kind']=='success' and isinstance(ans.get('result'),str) and len(ans['result'])==66 else 'UNKNOWN'}
        else:preview={'status':'UNKNOWN','reason':'only pre-existing one-PT smoke is established; capacity boundary did not exceed it'}
        boundary=max_shares_for_pt(state,low)
        blocks.append({'block_number':block,'block_hash':state['block_hash'],'loan_symbol':state['loan_symbol'],'pt_decimals':6,'smoke_request_id':item['quote']['smoke_quote']['request_id'],'historical_failed_size_request_ids':[x['request_id'] for x in item['quote']['pt_to_sy_quotes']],'lower_success_pt_raw':str(low),'upper_failure_pt_raw':str(high),'lower_bound_inclusive':True,'upper_bound_exclusive_for_success':True,'bracket_width_raw':str(high-low),'probes':probes,'max_steps':MAX_PER_BLOCK,'steps_used':len(probes),'sy_previewRedeem':preview,'morpho_capacity_shares':boundary,'cash_leg_reusd_to_loan':'UNKNOWN','net_cash':'UNKNOWN','gross_is_not_net':True})
    return {'schema':'gas-pt-capacity-v1','sample_scope':'two frozen exact historical blocks only: USDC 25829908, USDT 25829917','blocks':blocks,'limitations':['No generalization to the full wave or week.','The PT-to-SY interval is bounded only by observed successes/failures; no interpolation beyond the bracket.','reUSD-to-loan route, exact-block DEX liquidity, net profit, infra cost and G015 remain UNKNOWN.','1 PT quote success does not establish execution, actual seizure, capture or liquidation winner.'],'economic_status':'UNKNOWN'}

def audit(out:pathlib.Path=DATA)->dict:
    chosen,bindings=selected_inputs();stored=json.loads((out/'input_bindings.json').read_text())
    if stored!=bindings:raise ValueError('input file/pointer bindings mismatch')
    manifest=json.loads((out/'manifest.json').read_text())
    if manifest.get('input_files_sha256')!=bindings:raise ValueError('manifest input binding mismatch')
    if manifest.get('code_sha256')!=file_sha(pathlib.Path(__file__)):raise ValueError('actual code SHA mismatch')
    for name,digest in manifest['rpc_raw_sha256'].items():
        if file_sha(out/'rpc_raw'/name)!=digest:raise ValueError('new raw hash mismatch')
    ledger=[json.loads(x) for x in (out/'rpc_ledger.jsonl').read_text().splitlines() if x.strip()];budget=[json.loads(x) for x in BUDGET.read_text().splitlines() if x.strip()];journal={x['request_id']:x for x in budget}
    rows={}
    for r in ledger:
        req=(out/r['raw_request_file']).read_bytes();resp=(out/r['raw_response_file']).read_bytes()
        if sha(req)!=r['request_body_sha256'] or sha(resp)!=r['response_body_sha256']:raise ValueError('request/response raw SHA mismatch')
        q=json.loads(req);a=json.loads(resp);j=journal.get(r['reservation_id'])
        if q.get('id')!=r['request_id'] or a.get('id')!=q.get('id') or r.get('response_id')!=a.get('id') or r.get('method')!=q.get('method') or r.get('params')!=q.get('params') or j is None or j.get('request_body_sha256')!=sha(req) or j.get('params')!=q.get('params') or j.get('method')!=q.get('method'):raise ValueError('raw request/response/journal binding mismatch')
        rows[r['request_id']]=(q,a)
    stage=[x for x in budget if str(x.get('run','')).startswith(PREFIX)]
    if sum(int(x.get('cu_reserved',0)) for x in stage)>STAGE_CU or len(stage)>STAGE_RPC:raise ValueError('new stage budget exceeded')
    gaq=[x for x in budget if str(x.get('run','')).startswith('gaq-pt-route-')]
    if sum(int(x.get('cu_reserved',0)) for x in gaq)>50000 or len(gaq)>1000:raise ValueError('GAQ series budget exceeded')
    if len(stage)!=len(ledger) or any(x.get('request_id') not in rows for x in stage):raise ValueError('orphan stage reservation')
    result=json.loads((out/'capacity.json').read_text())
    for b,item in zip(result['blocks'],chosen):
        if int(b['block_number'])!=int(item['state']['block_number']) or b['block_hash']!=item['state']['block_hash'] or b['pt_decimals']!=6:raise ValueError('block or decimals binding mismatch')
        sizes=[int(x['amount_in_raw']) for x in b['probes']]
        if len(sizes)>MAX_PER_BLOCK or len(sizes)!=len(set(sizes)) or set(sizes)&set(item['known_sizes']):raise ValueError('probe cap or duplicate-size violation')
        low=1_000_000;high=item['upper_fail'];sel=selector('swapExactPtForSyStatic(address,uint256)')
        for p in b['probes']:
            q,a=rows[p['request_id']];amount=int(p['amount_in_raw']);state=item['state'];call=q['params'][0];data=call['data']
            if q['method']!='eth_call' or q['params'][-1]!=hex(int(state['block_number'])) or call['to'].lower()!=ROUTER.lower() or data[:10].lower()!=sel or data[10:74].lower()!=addrword(state['market_address']) or int(data[74:138],16)!=amount:raise ValueError('probe raw calldata/block binding mismatch')
            if 'result' in a:
                if len(a['result'])!=2+4*64 or p.get('status')!='PROVEN_VIEW_QUOTE' or p.get('response_kind')!='success':raise ValueError('success response length/status mismatch')
                low=max(low,amount)
            else:
                error=a.get('error',{})
                if error.get('code')!=3 or 'revert' not in str(error.get('message','')).lower() or p.get('status')!='UNKNOWN_REVERT':raise ValueError('non-revert response cannot bound capacity')
                raw_selector='0x'+error.get('data','')[2:10] if isinstance(error.get('data'),str) and len(error.get('data',''))>=10 else 'UNKNOWN'
                if p.get('revert_selector')!=raw_selector:raise ValueError('revert selector raw pointer mismatch')
                high=min(high,amount)
        preview=b['sy_previewRedeem']
        if preview.get('request_id'):
            low_probe=next((p for p in b['probes'] if int(p['amount_in_raw'])==low),None)
            if low_probe is None:
                if low!=1_000_000:raise ValueError('lower success raw request missing')
                smoke_row=next(r for r in [json.loads(x) for x in (BASE/'rpc_ledger.jsonl').read_text().splitlines()] if r['request_id']==item['quote']['smoke_quote']['request_id'])
                sy_out=int(raw_answer(smoke_row)['result'][2:66],16)
            else:
                _, low_response=rows[low_probe['request_id']];sy_out=int(low_response['result'][2:66],16)
            if int(preview['input_sy_raw'])!=sy_out:raise ValueError('SY preview amount is not bound to lower successful PT quote')
            q,a=rows[preview['request_id']];call=q['params'][0];data=call['data'];psel=selector('previewRedeem(address,uint256)')
            if q['method']!='eth_call' or q['params'][-1]!=hex(int(b['block_number'])) or call['to'].lower()!=SY.lower() or data[:10].lower()!=psel or data[10:74].lower()!=addrword(REUSD) or int(data[74:138],16)!=int(preview['input_sy_raw']):raise ValueError('previewRedeem raw request binding mismatch')
            if 'result' not in a or len(a['result'])!=66 or str(int(a['result'],16))!=preview['reusd_raw']:raise ValueError('previewRedeem output not rebuilt from raw')
        if b.get('morpho_capacity_shares')!=max_shares_for_pt(item['state'],low):raise ValueError('partial repaidShares math does not rebuild from frozen accrued state')
        if int(b['lower_success_pt_raw'])!=low or int(b['upper_failure_pt_raw'])!=high or int(b['bracket_width_raw'])!=high-low:raise ValueError('capacity bracket not rebuilt from raw response')
        if b.get('cash_leg_reusd_to_loan')!='UNKNOWN' or b.get('net_cash')!='UNKNOWN' or b.get('gross_is_not_net') is not True:raise ValueError('unsupported net cash claim')
    if len(result['blocks'])!=2:raise ValueError('block coverage mismatch')
    out_hashes=product_files(out)
    if manifest.get('output_files_sha256')!=out_hashes:raise ValueError('output hash mismatch')
    stdout=json.loads((out/'stdout.json').read_text())
    if stdout.get('capacity_sha256')!=file_sha(out/'capacity.json'):raise ValueError('stdout output SHA mismatch')
    if stdout.get('new_size_probes')!=sum(len(x['probes']) for x in result['blocks']) or stdout.get('total_rpc_requests')!=len(ledger) or stdout.get('reserved_cu')!=sum(int(x.get('cu_reserved',0)) for x in stage):raise ValueError('stdout counts/CU do not rebuild from raw')
    size_probes=sum(len(x['probes']) for x in result['blocks'])
    return {'status':'RAW_REBUILT','blocks':2,'new_size_probes':size_probes,'total_rpc_requests':len(ledger),'reserved_cu':sum(int(x.get('cu_reserved',0)) for x in stage),'capacity_sha256':file_sha(out/'capacity.json'),'rpc_ledger_sha256':file_sha(out/'rpc_ledger.jsonl'),'input_sha256':sha(json.dumps(bindings,sort_keys=True).encode())}

def finalize():
    result=run();write_json(DATA/'capacity.json',result)
    rawhash=files_sha(DATA/'rpc_raw') if (DATA/'rpc_raw').exists() else {}
    bindings=json.loads((DATA/'input_bindings.json').read_text())
    rpc_count=len([x for x in (DATA/'rpc_ledger.jsonl').read_text().splitlines() if x.strip()])
    (DATA/'stdout.json').write_text(json.dumps({'status':'COLLECTED','blocks':2,'new_size_probes':sum(len(x['probes']) for x in result['blocks']),'total_rpc_requests':rpc_count,'reserved_cu':26*rpc_count,'max_steps_per_block':MAX_PER_BLOCK,'rpc_raw_sha256':rawhash,'capacity_sha256':file_sha(DATA/'capacity.json')},indent=2,sort_keys=True)+'\n')
    output=product_files(DATA)
    write_json(DATA/'manifest.json',{'schema':'gas-pt-capacity-manifest-v1','run_prefix':PREFIX,'input_files_sha256':bindings,'rpc_raw_sha256':rawhash,'code_sha256':file_sha(pathlib.Path(__file__)),'output_files_sha256':output})
    print(json.dumps(audit(),sort_keys=True))

def seal_existing():
    chosen,bindings=selected_inputs();p=DATA/'capacity.json';result=json.loads(p.read_text())
    newrows={json.loads(x)['request_id']:json.loads(x) for x in (DATA/'rpc_ledger.jsonl').read_text().splitlines() if x.strip()}
    for b,item in zip(result['blocks'],chosen):
        b['smoke_request_id']=item['quote']['smoke_quote']['request_id']
        b['historical_failed_size_request_ids']=[x['request_id'] for x in item['quote']['pt_to_sy_quotes']]
        for probe in b['probes']:
            if probe['response_kind']=='revert':
                row=newrows[probe['request_id']];response=json.loads((DATA/row['raw_response_file']).read_bytes())
                error=response['error'];probe['revert_selector']='0x'+error.get('data','')[2:10] if isinstance(error.get('data'),str) and len(error.get('data',''))>=10 else 'UNKNOWN'
    write_json(p,result);(DATA/'input_bindings.json').write_text(json.dumps(bindings,indent=2,sort_keys=True)+'\n')
    summary=json.loads((DATA/'stdout.json').read_text());summary['capacity_sha256']=file_sha(p);summary['new_size_probes']=sum(len(x['probes']) for x in result['blocks']);summary['total_rpc_requests']=len((DATA/'rpc_ledger.jsonl').read_text().splitlines());summary['reserved_cu']=26*summary['total_rpc_requests'];write_json(DATA/'stdout.json',summary)
    rawhash={x:file_sha(DATA/'rpc_raw'/x) for x in sorted(y.name for y in (DATA/'rpc_raw').glob('*')) if (DATA/'rpc_raw'/x).is_file()}
    write_json(DATA/'manifest.json',{'schema':'gas-pt-capacity-manifest-v1','run_prefix':PREFIX,'input_files_sha256':bindings,'rpc_raw_sha256':rawhash,'code_sha256':file_sha(pathlib.Path(__file__)),'output_files_sha256':product_files(DATA)})
    print(json.dumps(audit(),sort_keys=True))

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--collect',action='store_true');ap.add_argument('--offline-audit',action='store_true');ap.add_argument('--seal-existing',action='store_true');ap.add_argument('--out',type=pathlib.Path,default=DATA);a=ap.parse_args()
    if a.offline_audit:print(json.dumps(audit(a.out),sort_keys=True))
    elif a.seal_existing:seal_existing()
    elif a.collect:finalize()
    else:ap.error('choose --collect or --offline-audit')
if __name__=='__main__':main()
