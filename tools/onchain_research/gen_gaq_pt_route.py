#!/usr/bin/env python3
"""Fail-closed historical PT cash-exit evidence matrix for G-AQ phase 1."""
from __future__ import annotations
import argparse, base64, datetime as dt, fcntl, hashlib, json, os, pathlib, sys, time, urllib.parse, urllib.request, urllib.error, uuid
from typing import Any

INPUT = pathlib.Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/ga2_eth_wave/out')
REVIEW = pathlib.Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/ga2_eth_wave/parent-review1/evidence.json')
SOURCE0=pathlib.Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/gen/ga_morpho_wave/out')
OUT = pathlib.Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/gaq_pt_route/out')
REPAIR_OUT = OUT/'repair-out'
DOCS = pathlib.Path('docs/onchain-research/gen')
TARGET_PT='0xeCfaFdC7741323a945A163ed068B5a3C43483957'
WAD=10**18
BUDGET=pathlib.Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/ga-key2-budget/journal.jsonl')
RPC_LEDGER=OUT/'rpc_ledger.jsonl'
SOURCE_SNAP=pathlib.Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/gaq_pt_route/source_snapshots')
MORPHO_SOURCE=pathlib.Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g013/run/morpho_src')
COST={'eth_call':26,'eth_getCode':1000}
MARKET_CANDIDATE='0x13285bcbc27f92b47b4edb99d744c07b48c977c0'

def sha(path:pathlib.Path)->str: return hashlib.sha256(path.read_bytes()).hexdigest()
def checked_json(path:pathlib.Path): return json.loads(path.read_text())
def verify_ledger(path:pathlib.Path)->dict[str,dict]:
    rows={}
    for line in path.read_text().splitlines():
        r=json.loads(line); rid=r.get('request_id')
        if not rid or rid in rows: raise ValueError('duplicate/missing request id')
        raw=r.get('request_body','').encode()
        if hashlib.sha256(raw).hexdigest()!=r.get('request_body_sha256'): raise ValueError('request body SHA mismatch')
        req=json.loads(raw)
        if req.get('id')!=rid or req.get('method')!=r.get('method') or req.get('params')!=r.get('params'): raise ValueError('request raw binding mismatch')
        if r.get('response_redacted_unverifiable'): raise ValueError('secret response body refused')
        body=base64.b64decode(r.get('response_body_b64') or '')
        if hashlib.sha256(body).hexdigest()!=r.get('response_body_sha256'): raise ValueError('response body SHA mismatch')
        resp=json.loads(body)
        if resp.get('id')!=rid or resp.get('id')!=r.get('response_id'): raise ValueError('response id mismatch')
        rows[rid]=r
    return rows

def verify_input()->tuple[list[dict],dict]:
    manifest=checked_json(INPUT/'source_manifest.json')
    for filename,key in [('state_33x3.json','state_sha256'),('smoke.json','smoke_sha256'),('rpc_ledger.jsonl','rpc_ledger_sha256'),('summary.json','summary_sha256'),('quote_attempts.json','quote_attempts_sha256'),('stdout.log','stdout_sha256')]:
        if sha(INPUT/filename)!=manifest[key]: raise ValueError(f'input hash mismatch: {filename}')
    summary=checked_json(INPUT/'summary.json'); review=checked_json(REVIEW)
    source_contract=manifest.get('input',{})
    if sha(SOURCE0/'manifest.json')!=source_contract.get('manifest_sha256') or sha(SOURCE0/'events_rawall.jsonl')!=source_contract.get('events_sha256'): raise ValueError('phase0 input manifest/events hash mismatch')
    raw_hashes=source_contract.get('raw_page_sha256',{})
    if not raw_hashes or any(sha(SOURCE0/name)!=digest for name,digest in raw_hashes.items()): raise ValueError('phase0 raw input page hash mismatch')
    source_snapshot_manifest=checked_json(SOURCE_SNAP/'manifest.json')
    for item in source_snapshot_manifest.get('snapshots',[]):
        if sha(SOURCE_SNAP/item['file'])!=item['sha256']: raise ValueError('primary source snapshot SHA mismatch')
    candidate=checked_json(SOURCE_SNAP/'candidate_identity.json').get('candidate',[])
    if len(candidate)!=1 or candidate[0].get('pt','').lower()!='1-'+TARGET_PT.lower() or candidate[0].get('address','').lower()!=MARKET_CANDIDATE.lower(): raise ValueError('current Pendle discovery candidate binding mismatch')
    if summary.get('status')!='VERIFIED' or summary.get('state_evidence_verified')!=99 or review.get('states_independent_integer_verified')!=99 or review.get('counts',{}).get('unhealthy')!=24: raise ValueError('frozen GA2 contract not met')
    ledger=verify_ledger(INPUT/'rpc_ledger.jsonl'); data=checked_json(INPUT/'state_33x3.json')['records']; selected=[]
    for record in data:
        event=record['event']
        if event.get('collateral_asset','').lower()!=TARGET_PT.lower(): continue
        for delta,st in record['deltas'].items():
            if st.get('status')!='VERIFIED' or not st.get('semantic_evidence_verified'): continue
            if int(st['borrow_assets_raw'])<=0 or int(st['hf_wad'])>=WAD: continue
            oid,iid=st.get('oracle_request_id'),st.get('irm_request_id')
            if not oid or not iid or oid not in ledger or iid not in ledger: raise ValueError('repaired oracle/IRM request missing')
            for rid in (oid,iid):
                rr=ledger[rid]
                if rr['method']!='eth_call' or int(rr['params'][-1],16)!=int(st['block_number']): raise ValueError('repaired statepoint request/block mismatch')
            oracle_record,irm_record=ledger[oid],ledger[iid]
            oracle_result=json.loads(base64.b64decode(oracle_record['response_body_b64']))['result']
            irm_result=json.loads(base64.b64decode(irm_record['response_body_b64']))['result']
            if int(oracle_result,16)!=int(st['oracle_price']) or int(irm_result,16)!=int(st['irm_rate_wad']): raise ValueError('repaired oracle/IRM result-value mismatch')
            if oracle_record['params'][0]['to'].lower()!='0x'+f"{int(st['params'][2]):040x}" or irm_record['params'][0]['to'].lower()!='0x'+f"{int(st['params'][3]):040x}": raise ValueError('repaired oracle/IRM target address mismatch')
            state_ids=st.get('request_ids',[])
            if len(state_ids)<6 or any(x not in ledger for x in state_ids): raise ValueError('state request references incomplete')
            # request_ids[3:5] are the original first-pass oracle/IRM attempts;
            # deliberately ignore them and bind the accepted repaired IDs below.
            morpho='0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb'; mid=event['market_id']; borrower=event['borrower']; tag=hex(int(st['block_number']))
            word=lambda n:f'{int(n):064x}'
            calls=[('0x5c60e39a'+mid[2:],st['market']),('0x93c52062'+mid[2:]+word(int(borrower,16)),st['position']),('0x2c3c9157'+mid[2:],st['params'])]
            for rid,(data,expected) in zip(state_ids[:3],calls):
                rr=ledger[rid]; response=json.loads(base64.b64decode(rr['response_body_b64']))
                if rr['method']!='eth_call' or rr['params']!=[{'to':morpho,'data':data},tag] or [int(w,16) for w in decode_words(response.get('result',''))]!=[int(v) for v in expected]: raise ValueError('state market/position/params raw binding mismatch')
            blockrec=ledger[state_ids[5]]; breq=blockrec['params']; blockobj=json.loads(base64.b64decode(blockrec['response_body_b64']))['result']
            if blockrec['method']!='eth_getBlockByNumber' or breq!=[tag,False] or int(blockobj['number'],16)!=int(st['block_number']) or blockobj['hash'].lower()!=st['block_hash'].lower() or int(blockobj['timestamp'],16)!=int(st['timestamp']): raise ValueError('state block timestamp/hash raw binding mismatch')
            oracle_data='0xa035b1fe'; irm_data='0x8c00bf6b'+''.join(word(v) for v in list(map(int,st['params']))+list(map(int,st['market'])))
            for rid,address,data,expected in ((oid,'0x'+f"{int(st['params'][2]):040x}",oracle_data,int(st['oracle_price'])),(iid,'0x'+f"{int(st['params'][3]):040x}",irm_data,int(st['irm_rate_wad']))):
                rr=ledger[rid]; response=json.loads(base64.b64decode(rr['response_body_b64']))
                if rr['params']!=[{'to':address,'data':data},tag] or int(response.get('result','0x0'),16)!=expected: raise ValueError('repaired oracle/IRM raw calldata/response mismatch')
            selected.append((record,delta,st))
    if len(selected)!=24: raise ValueError(f'eligible target count mismatch: {len(selected)}')
    if review.get('output_SHA_verified')!=5: raise ValueError('review output SHA contract mismatch')
    return selected, {'source_manifest_sha256':sha(INPUT/'source_manifest.json'),'review_evidence_sha256':sha(REVIEW),'state_sha256':sha(INPUT/'state_33x3.json'),'ledger_sha256':sha(INPUT/'rpc_ledger.jsonl'),'summary_sha256':sha(INPUT/'summary.json'),'quote_attempts_sha256':sha(INPUT/'quote_attempts.json'),'verified_ledger_requests':len(ledger),'phase0_manifest_sha256':sha(SOURCE0/'manifest.json'),'phase0_events_sha256':sha(SOURCE0/'events_rawall.jsonl'),'phase0_raw_pages_verified':len(raw_hashes),'pendle_source_manifest_sha256':sha(SOURCE_SNAP/'manifest.json'),'pendle_candidate_sha256':sha(SOURCE_SNAP/'candidate_identity.json'),'pendle_api_pages_sha256':sha(SOURCE_SNAP/'markets_api_pages.json')}

def validate_quote_input(*, expected_input:str, expected_output:str, actual_input:str, actual_output:str, expected_block:int, actual_block:int, expiry:int, timestamp:int, quote:dict|None)->dict:
    if actual_input.lower()!=expected_input.lower() or actual_output.lower()!=expected_output.lower(): raise ValueError('quote token mismatch')
    if expected_block!=actual_block: raise ValueError('quote block mismatch')
    if timestamp>=expiry: raise ValueError('market expired')
    if not quote or quote.get('status')!='success' or quote.get('amount_out_raw') is None: return {'status':'UNKNOWN','reason':'no authoritative view quote'}
    if int(quote['amount_in_raw'])<=0 or int(quote['amount_out_raw'])<=0: raise ValueError('invalid quote amounts')
    return {'status':'PROVEN_VIEW_QUOTE','amount_in_raw':str(int(quote['amount_in_raw'])),'amount_out_raw':str(int(quote['amount_out_raw']))}

def guard_budget(reserved:int, requested:int, cap:int=50000)->None:
    if reserved<0 or requested<0 or reserved+requested>cap: raise RuntimeError('STAGE_CU_BUDGET_EXHAUSTED')
def guard_http_budget(reserved:int, requested:int=1, cap:int=1000)->None:
    if reserved<0 or requested<0 or reserved+requested>cap: raise RuntimeError('STAGE_HTTP_BUDGET_EXHAUSTED')

def stage_reservations(rows:list[dict], prefix:str='gaq-pt-route-')->tuple[int,int]:
    """Count every durable stage reservation, including requests with no RPC ledger row."""
    stage=[r for r in rows if str(r.get('run','')).startswith(prefix)]
    return sum(int(r.get('cu_reserved',0)) for r in stage),len(stage)

def read_budget_rows(path:pathlib.Path=BUDGET)->list[dict]:
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]

def guard_stage_dispatch(rows:list[dict],cost:int,requested_http:int=1)->tuple[int,int]:
    used_cu,used_http=stage_reservations(rows)
    guard_budget(used_cu,cost)
    guard_http_budget(used_http,requested_http)
    return used_cu,used_http
def guard_rpc_response(status:int, body:bytes)->None:
    low=body.lower()
    if status==429 or b'rate limit' in low or b'too many requests' in low: raise RuntimeError('RATE_LIMIT_STOP')
def guard_secret_body(body:bytes,secret:str)->tuple[bytes,bool]:
    return (b'',True) if secret and secret.encode() in body else (body,False)

def decode_words(raw:str)->list[str]:
    if not raw or raw=='0x' or not raw.startswith('0x'): return []
    data=raw[2:]
    if len(data)%64: raise ValueError('ABI response length is not word aligned')
    return [data[i:i+64] for i in range(0,len(data),64)]

def validate_market_probes(matrix:dict,ledger_path:pathlib.Path)->int:
    ledger=verify_ledger(ledger_path); hist=matrix.get('historical_market_probe',{}); probes=hist.get('probes',[])
    if hist.get('actual_cash_quotes')!=0 or len(probes)!=4: raise ValueError('unexpected historical market probe/quote count')
    states={(int(r['block_number']),r['loan_symbol']):r for r in matrix['rows']}
    seen=set()
    for p in probes:
        block=int(p['block_number']); symbol=p['loan_symbol']; key=(block,symbol)
        if key not in states or key in seen: raise ValueError('market probe not uniquely bound to target statepoint')
        seen.add(key); state=states[key]
        if p.get('block_hash')!=state['block_hash'] or int(p.get('timestamp',-1))!=int(state['timestamp']): raise ValueError('market probe block hash/timestamp mismatch')
        ids=[p[k] for k in ('get_code_request_id','read_tokens_request_id','expiry_request_id','sy_asset_info_request_id','sy_tokens_out_request_id')]
        if any(rid not in ledger for rid in ids): raise ValueError('market metadata request id absent from raw ledger')
        reqs=[ledger[rid] for rid in ids]
        expected_methods=['eth_getCode']+['eth_call']*4
        expected_targets=[p['market']]*3+[p['decoded_sy_pt_yt'][0]]*2
        expected_selectors=[None,'0x2c8ce6bc','0xe184c9be','0xa40bee50','0x071bc3c9']
        for i,(r,method,target,selector) in enumerate(zip(reqs,expected_methods,expected_targets,expected_selectors)):
            if r['method']!=method or int(r['params'][-1],16)!=block: raise ValueError('metadata raw method/block mismatch')
            actual_target=r['params'][0] if method=='eth_getCode' else r['params'][0].get('to','')
            if actual_target.lower()!=target.lower(): raise ValueError('metadata raw target mismatch')
            if selector and r['params'][0].get('data','').lower()!=selector: raise ValueError('metadata raw selector mismatch')
        vals=[json.loads(base64.b64decode(r['response_body_b64']))['result'] for r in reqs]
        if not vals[0] or vals[0]=='0x' or max(0,(len(vals[0])-2)//2)!=int(p['code_bytes']): raise ValueError('metadata getCode content mismatch')
        rw=decode_words(vals[1]); tokens=['0x'+w[-40:] for w in rw]
        if tokens!=p['decoded_sy_pt_yt'] or vals[1].lower()!=p['read_tokens_raw'].lower(): raise ValueError('readTokens raw decoding mismatch')
        expiry=int(vals[2],16) if vals[2] and vals[2]!='0x' else None
        if expiry!=p['expiry'] or expiry is None or expiry<=int(state['timestamp']): raise ValueError('historical market expiry mismatch')
        aw=decode_words(vals[3]); info={'asset_type':int(aw[0],16),'asset_address':'0x'+aw[1][-40:],'asset_decimals':int(aw[2],16)} if len(aw)>=3 else None
        if info!=p['sy_asset_info'] or vals[3].lower()!=p['sy_asset_info_raw'].lower(): raise ValueError('SY assetInfo raw decoding mismatch')
        tw=decode_words(vals[4]); off=int(tw[0],16)//32; count=int(tw[off],16); redeem=['0x'+w[-40:] for w in tw[off+1:off+1+count]]
        if redeem!=p['redeem_tokens'] or vals[4].lower()!=p['sy_get_tokens_out_raw'].lower(): raise ValueError('SY getTokensOut raw decoding mismatch')
        if tokens[1].lower()!=TARGET_PT.lower() or p.get('status')!='HISTORICAL_MARKET_METADATA_VERIFIED': raise ValueError('market PT identity/status mismatch')
    if len(seen)!=4: raise ValueError('metadata probe coverage mismatch')
    return len(seen)

def redact_url(url:str, secret:str)->str:
    return url.replace(secret,'[REDACTED]') if secret else url

def _rpc_url()->tuple[str,str]:
    raw=os.environ.get('STATE_RPC_URL','');
    if not raw: raise RuntimeError('STATE_RPC_URL_MISSING')
    secret=raw.rstrip('/').rsplit('/',1)[-1]
    provider=os.environ.get('GA_RPC_PROVIDER','alchemy').lower()
    if provider=='alchemy': return 'https://eth-mainnet.g.alchemy.com/v2/'+secret,secret
    if provider=='custom':
        endpoint=os.environ.get('GA_RPC_ENDPOINT','')
        if not endpoint.startswith(('http://','https://')): raise RuntimeError('CUSTOM_RPC_ENDPOINT_MISSING')
        return endpoint,secret
    raise RuntimeError('RPC_PROVIDER_NOT_ALLOWED')

def _rpc_call(method:str,params:list,run_id:str,n:int,url:str,secret:str)->Any:
    if method not in COST: raise RuntimeError('METHOD_NOT_ALLOWLISTED')
    rid=f'{run_id}-{n:04d}'; req={'jsonrpc':'2.0','id':rid,'method':method,'params':params}; payload=json.dumps(req,separators=(',',':')).encode()
    with BUDGET.open('a+') as f:
        fcntl.flock(f.fileno(),fcntl.LOCK_EX); f.seek(0); rows=[json.loads(x) for x in f if x.strip()]; used=sum(int(x.get('cu_reserved',0)) for x in rows)
        guard_budget(used, COST[method],800000)
        if any(x.get('request_id')==rid for x in rows): raise RuntimeError('GLOBAL_REQUEST_ID_COLLISION')
        if any(str(x.get('request_id','')).startswith('gaq-pt-route-') and x.get('request_id')==rid for x in rows): raise RuntimeError('STAGE_REQUEST_ID_COLLISION')
        guard_stage_dispatch(rows,COST[method])
        stamps=[x.get('dispatch_utc') or x.get('utc') for x in rows if x.get('dispatch_utc') or x.get('utc')]
        if stamps:
            try:
                elapsed=(dt.datetime.now(dt.timezone.utc)-dt.datetime.fromisoformat(stamps[-1].replace('Z','+00:00'))).total_seconds()
                if elapsed<1: time.sleep(1-elapsed)
            except (ValueError,TypeError): raise RuntimeError('BUDGET_TIMESTAMP_INVALID')
        now=dt.datetime.now(dt.timezone.utc).isoformat(); f.seek(0,os.SEEK_END); f.write(json.dumps({'utc':now,'dispatch_utc':now,'run':run_id,'request_id':rid,'method':method,'params':params,'request_body_sha256':hashlib.sha256(payload).hexdigest(),'cu_reserved':COST[method],'cumulative_cu_reserved':used+COST[method]})+'\n');f.flush();os.fsync(f.fileno());fcntl.flock(f.fileno(),fcntl.LOCK_UN)
    reqobj=urllib.request.Request(url,data=payload,headers={'content-type':'application/json'},method='POST'); status=None; body=b''; err=None
    try:
        with urllib.request.urlopen(reqobj,timeout=20) as resp: status=resp.status;body=resp.read()
    except urllib.error.HTTPError as e: status=e.code;body=e.read();err='HTTP_ERROR'
    except Exception as e: err=type(e).__name__
    body,secret_refused=guard_secret_body(body,secret)
    if secret_refused: err='SECRET_BODY_UNVERIFIABLE'
    try: obj=json.loads(body) if body else {}
    except Exception: obj={}
    record={'run_id':run_id,'request_id':rid,'response_id':obj.get('id'),'method':method,'params':params,'http_status':status,'request_body':payload.decode(),'request_body_sha256':hashlib.sha256(payload).hexdigest(),'response_body_sha256':hashlib.sha256(body).hexdigest(),'response_body_b64':base64.b64encode(body).decode(),'error':err or obj.get('error'),'endpoint':'https://eth-mainnet.g.alchemy.com/v2/***' if 'eth-mainnet.g.alchemy.com' in url else 'custom://***/***','reservation_id':rid,'cu_reserved':COST[method]}
    RPC_LEDGER.parent.mkdir(parents=True,exist_ok=True)
    with RPC_LEDGER.open('a') as f:f.write(json.dumps(record)+'\n');f.flush();os.fsync(f.fileno())
    if status==429 or b'rate limit' in body.lower() or b'too many requests' in body.lower(): raise RuntimeError('RATE_LIMIT_STOP')
    if err=='SECRET_BODY_UNVERIFIABLE': raise RuntimeError('SECRET_BODY_UNVERIFIABLE')
    if obj.get('id')!=rid: raise RuntimeError('RESPONSE_ID_MISMATCH')
    if obj.get('error'): raise RuntimeError('RPC_ERROR')
    return obj.get('result')

def probe_market(rows:list[tuple[dict,str,dict]])->dict:
    url,secret=_rpc_url(); run_id='gaq-pt-route-'+uuid.uuid4().hex[:12]; out=[]
    # Select two historical statepoints for each loan denomination, grouped by unique block.
    chosen=[]
    for symbol in ('USDC','USDT'):
        group=[]
        for row in rows:
            if row[0]['event'].get('loan_symbol')==symbol and int(row[2]['block_number']) not in [x[2]['block_number'] for x in group]: group.append(row)
        chosen.extend(group[:2])
    for i,(rec,delta,state) in enumerate(chosen,1):
        block=int(state['block_number']); tag=hex(block)
        code=_rpc_call('eth_getCode',[MARKET_CANDIDATE,tag],run_id,5*i-4,url,secret)
        raw=_rpc_call('eth_call',[{'to':MARKET_CANDIDATE,'data':'0x2c8ce6bc'},tag],run_id,5*i-3,url,secret)
        words=[raw[2+j:2+j+64] for j in range(0,len(raw)-2,64)] if raw and raw!='0x' else []
        tokens=['0x'+w[-40:] for w in words]
        expiry_raw=_rpc_call('eth_call',[{'to':MARKET_CANDIDATE,'data':'0xe184c9be'},tag],run_id,5*i-2,url,secret)
        expiry=int(expiry_raw,16) if expiry_raw and expiry_raw!='0x' else None
        sy=tokens[0] if tokens else '0x0000000000000000000000000000000000000000'
        ai=_rpc_call('eth_call',[{'to':sy,'data':'0xa40bee50'},tag],run_id,5*i-1,url,secret)
        to=_rpc_call('eth_call',[{'to':sy,'data':'0x071bc3c9'},tag],run_id,5*i,url,secret)
        aiw=[ai[2+j:2+j+64] for j in range(0,len(ai)-2,64)] if ai and ai!='0x' else []
        asset_info={'asset_type':int(aiw[0],16),'asset_address':'0x'+aiw[1][-40:],'asset_decimals':int(aiw[2],16)} if len(aiw)>=3 else None
        tow=[to[2+j:2+j+64] for j in range(0,len(to)-2,64)] if to and to!='0x' else []
        offset=int(tow[0],16) if tow else 0; start=offset//32; count=int(tow[start],16) if len(tow)>start else 0
        redeem_tokens=['0x'+w[-40:] for w in tow[start+1:start+1+count]]
        valid=len(tokens)>=3 and tokens[1].lower()==TARGET_PT.lower() and tokens[0].lower()=='0x9487bd5a3b16ecb5f3184453e3ee75b800141648' and tokens[2].lower()=='0xa8bd3b21291ace53927b35563fc80615919e63d7'
        out.append({'block_number':block,'block_hash':state['block_hash'],'timestamp':int(state['timestamp']),'loan_symbol':rec['event']['loan_symbol'],'loan_address':rec['event']['loan_asset'],'market':MARKET_CANDIDATE,'get_code_request_id':f'{run_id}-{5*i-4:04d}','read_tokens_request_id':f'{run_id}-{5*i-3:04d}','expiry_request_id':f'{run_id}-{5*i-2:04d}','sy_asset_info_request_id':f'{run_id}-{5*i-1:04d}','sy_tokens_out_request_id':f'{run_id}-{5*i:04d}','code_bytes':max(0,(len(code)-2)//2) if code else 0,'read_tokens_raw':raw,'decoded_sy_pt_yt':tokens,'expiry':expiry,'sy_asset_info_raw':ai,'sy_asset_info':asset_info,'sy_get_tokens_out_raw':to,'redeem_tokens':redeem_tokens,'loan_asset_directly_redeemable':rec['event']['loan_asset'].lower() in [x.lower() for x in redeem_tokens],'pt_identity_match':valid,'status':'HISTORICAL_MARKET_METADATA_VERIFIED' if valid and code and code!='0x' and expiry and expiry>int(state['timestamp']) and asset_info else 'CANDIDATE_REJECTED_OR_UNKNOWN'})
    return {'run_id':run_id,'probes':out,'candidate_source':'Pendle current directory only; historical acceptance based on exact-block code/readTokens results','actual_cash_quotes':0}

def mul_div_up(a:int,b:int,d:int)->int:
    if min(a,b)<0 or d<=0: raise ValueError('invalid unsigned operands')
    return (a*b+d-1)//d

def taylor_compounded(rate:int,elapsed:int)->int:
    if rate<0 or elapsed<0: raise ValueError('invalid unsigned rate/elapsed')
    first=rate*elapsed; second=first*first//(2*WAD); third=second*first//(3*WAD)
    return first+second+third

def accrue_borrow_assets(total_assets:int,rate:int,elapsed:int)->tuple[int,int]:
    factor=taylor_compounded(rate,elapsed)
    interest=total_assets*factor//WAD
    return interest,total_assets+interest

def shares_to_assets(shares:int,total_assets:int,total_shares:int,round_up:bool)->int:
    if min(shares,total_assets,total_shares)<0: raise ValueError('invalid unsigned share conversion')
    n=shares*(total_assets+1); d=total_shares+10**6
    return (n+d-1)//d if round_up and n else n//d

def liquidation_ceiling(collateral:int,debt_assets:int,price:int,lltv:int,repay_shares:int,total_borrow_shares:int,total_borrow_assets:int,position_shares:int|None=None)->dict:
    """Exact Morpho Blue liquidate(repaidShares) math; infeasible seizure never clamps."""
    if min(collateral,debt_assets,price,lltv,repay_shares,total_borrow_shares,total_borrow_assets)<0 or price==0 or lltv>=WAD: raise ValueError('invalid unsigned inputs')
    if position_shares is not None and shares_to_assets(position_shares,total_borrow_assets,total_borrow_shares,True)!=debt_assets: raise ValueError('debt_assets witness mismatch')
    cursor=3*WAD//10; max_lif=115*WAD//100
    lif=min(max_lif, WAD*WAD//(WAD-((cursor*(WAD-lltv))//WAD)))
    repay_assets=shares_to_assets(repay_shares,total_borrow_assets,total_borrow_shares,True)
    repay_assets_down=shares_to_assets(repay_shares,total_borrow_assets,total_borrow_shares,False)
    seized=(repay_assets_down*lif//WAD)*(10**36)//price
    feasible=seized<=collateral
    return {'repay_shares_raw':str(repay_shares),'repay_assets_ceiling_raw':str(repay_assets),'liquidation_incentive_factor_wad':str(lif),'collateral_seized_ceiling_raw':str(seized) if feasible else 'UNKNOWN_INFEASIBLE','proposed_seized_raw':str(seized),'all_collateral_ceiling_raw':str(collateral),'feasible':feasible,'capturable_amount':'UNKNOWN'}

def max_feasible_shares(collateral:int,price:int,lltv:int,position_shares:int,total_borrow_shares:int,total_borrow_assets:int)->int:
    lo,hi=0,position_shares
    while lo<hi:
        mid=(lo+hi+1)//2
        if liquidation_ceiling(collateral,0,price,lltv,mid,total_borrow_shares,total_borrow_assets)['feasible']: lo=mid
        else: hi=mid-1
    return lo

def repayment_scenarios(collateral:int,price:int,lltv:int,shares:int,total_assets:int,total_shares:int,debt_assets:int)->list[dict]:
    scenarios=[]
    for pct in (25,50,100):
        repay_shares=shares*pct//100
        result=liquidation_ceiling(collateral,debt_assets,price,lltv,repay_shares,total_shares,total_assets,shares)
        result.update({'scenario':f'{pct}% borrower debt shares ceiling','percentage':pct})
        if not result['feasible']:
            cap=max_feasible_shares(collateral,price,lltv,shares,total_shares,total_assets)
            capmath=liquidation_ceiling(collateral,debt_assets,price,lltv,cap,total_shares,total_assets,shares)
            result['maximum_feasible_shares_ceiling_raw']=str(cap); result['maximum_feasible_repay_assets_ceiling_raw']=capmath['repay_assets_ceiling_raw']
        scenarios.append(result)
    return scenarios

def build()->dict:
    selected,bind=verify_input(); rows=[]
    for rec,delta,s in selected:
        ev=rec['event']; eventkey=f"{ev['chain_id']}:{ev['txhash']}:{ev['event_id']}"
        coll=int(s['collateral_raw']); debt=int(s['borrow_assets_raw']); lltv=int(s['params'][4]); price=int(s['oracle_price'])
        _sa,_ss,base_assets,base_shares,last_update,_fee=s['market']; elapsed=int(s['timestamp'])-int(last_update)
        if elapsed<0: raise ValueError('block timestamp precedes market lastUpdate')
        interest,accrued_assets=accrue_borrow_assets(int(base_assets),int(s['irm_rate_wad']),elapsed)
        max_shares=int(s['position'][1]); recomputed=shares_to_assets(max_shares,accrued_assets,int(base_shares),True)
        if recomputed!=debt: raise ValueError(f'accrued debt witness mismatch at {s["block_number"]}: {recomputed} != {debt}')
        accrual={'market_total_borrow_assets_raw':str(base_assets),'market_total_borrow_shares_raw':str(base_shares),'market_last_update':int(last_update),'block_timestamp':int(s['timestamp']),'elapsed_seconds':elapsed,'irm_borrow_rate_wad':str(s['irm_rate_wad']),'taylor_compounded_factor_wad':str(taylor_compounded(int(s['irm_rate_wad']),elapsed)),'interest_assets_raw':str(interest),'accrued_total_borrow_assets_raw':str(accrued_assets),'accepted_position_debt_assets_raw':str(debt),'recomputed_position_debt_assets_raw':str(recomputed),'full_share_debt_witness_matches':True,'irm_request_id':s['irm_request_id'],'block_number':int(s['block_number'])}
        ceiling=liquidation_ceiling(coll,debt,price,lltv,max_shares,int(base_shares),accrued_assets,max_shares)
        scenarios=repayment_scenarios(coll,price,lltv,max_shares,accrued_assets,int(base_shares),debt)
        rows.append({'event_key':eventkey,'delta':int(delta),'block_number':int(s['block_number']),'block_hash':s['block_hash'],'block_tag':hex(int(s['block_number'])),'timestamp':int(s['timestamp']),'borrower':ev['borrower'],'market_id':ev['market_id'],'pt_address':ev['collateral_asset'],'loan_address':ev['loan_asset'],'loan_symbol':ev['loan_symbol'],'pt_decimals':'UNKNOWN','loan_decimals':6 if ev['loan_symbol'] in ('USDC','USDT') else None,'event_decimals_untrusted_for_pt':ev['decimals'],'oracle_price_raw':str(price),'lltv_wad':str(lltv),'debt_assets_raw':str(debt),'debt_shares_raw':str(max_shares),'collateral_raw':str(coll),'accrued_state':accrual,'proposed_repay':ceiling,'proposed_repay_scenarios':scenarios,'route_classification':'UNKNOWN','route_reason':'Historical Pendle market metadata is verified only for the four probe blocks. Its SY redeem-token set does not establish a USDC/USDT route or quote; DEX/redeem composition and same-block output quote remain unproven. Existing GA2 direct Uniswap V3 probes only ruled out those 96 tested direct fee-tier pools.','market_address':None,'sy_address':None,'yt_address':None,'underlying_address':None,'quote':None,'cash_output_asset_address':'UNKNOWN','cash_output_raw':'UNKNOWN','net_repayment_native':'UNKNOWN','net_repayment_usd':'UNKNOWN','native_fee_eth':'UNKNOWN','fee_costs':'UNKNOWN','causality':'UNKNOWN','repair_oracle_request_id':s['oracle_request_id'],'repair_irm_request_id':s['irm_request_id']})
    morpho_hashes={'Morpho.sol':sha(SOURCE_SNAP/'Morpho.sol'),**{f:sha(MORPHO_SOURCE/f) for f in ('MathLib.sol','SharesMathLib.sol','ConstantsLib.sol')}}
    morpho_urls={'Morpho.sol':'https://raw.githubusercontent.com/morpho-org/morpho-blue/main/src/Morpho.sol','MathLib.sol':'https://raw.githubusercontent.com/morpho-org/morpho-blue/main/src/libraries/MathLib.sol','SharesMathLib.sol':'https://raw.githubusercontent.com/morpho-org/morpho-blue/main/src/libraries/SharesMathLib.sol','ConstantsLib.sol':'https://raw.githubusercontent.com/morpho-org/morpho-blue/main/src/libraries/ConstantsLib.sol'}
    return {'schema':'gaq-pt-route-v1-repaired','created_utc':'2026-10-11','input_bindings':bind,'morpho_math_sources':{'urls':morpho_urls,'sha256':morpho_hashes},'target_pt':TARGET_PT,'eligible_statepoints':24,'route_metadata_probes':4,'actual_quotes':0,'rows':rows,'economic_gate':{'net_usd':'UNKNOWN','reason':'No proven cash exit quote, historical FX, receipt gas/L1/fee, flash/capital cost, or winner causality.'},'quote_missing_conditions':['No exact-size historical PT->SY view quote/simulation at each target block.','No exact-block market readState balances or applied market fee quote bound to an input size.','No exact-block SY previewRedeem amount for the PT swap result, and no proven output token matching either loan.','No historical reUSD->USDC or reUSD->USDT DEX route/pool, liquidity, fee, decimals, or authoritative output quote.','No historical receipt gas/L1/fee, flash/capital cost, FX, or liquidation capture causality evidence.'],'limitations':['Current Pendle directory is candidate discovery only; accepted historical identity requires exact-block code/readTokens evidence.','No point quote or zero quote is emitted for missing routes.','Repayment values are ceilings; infeasible seizures are marked and never clamped. Captured amount remains UNKNOWN.','All collateral is an upper bound only; actual position and capture causality remain UNKNOWN.','PT decimals are UNKNOWN; raw PT quantities are not normalized.','Historical peg is not assumed.','No three-wave aggregate pass, route abandonment, or G015 economics conclusion.']}

def audit_saved(out:pathlib.Path)->dict:
    selected,bindings=verify_input(); matrix_path=out/'route_matrix.json'; manifest_path=out/'manifest.json'; rawpath=out/'rpc_ledger.jsonl'
    if not matrix_path.exists() or not manifest_path.exists() or not rawpath.exists(): raise ValueError('saved repair output/raw ledger missing')
    matrix=checked_json(matrix_path); manifest=checked_json(manifest_path)
    if sha(matrix_path)!=manifest.get('matrix_sha256') or len(matrix.get('rows',[]))!=24: raise ValueError('saved matrix hash/row count mismatch')
    if matrix.get('input_bindings')!=bindings: raise ValueError('saved input binding mismatch')
    if manifest.get('rpc_ledger_sha256')!=sha(rawpath): raise ValueError('repair raw ledger hash mismatch')
    rawledger=verify_ledger(rawpath)
    probes=validate_market_probes(matrix,rawpath)
    if manifest.get('legacy_proposal_sha256')!=sha(OUT/'route_matrix.json') or manifest.get('legacy_rpc_ledger_sha256')!=sha(RPC_LEDGER): raise ValueError('immutable first proposal/ledger binding mismatch')
    if matrix.get('source_artifact_bindings')!={'legacy_proposal_sha256':sha(OUT/'route_matrix.json'),'legacy_manifest_sha256':sha(OUT/'manifest.json'),'legacy_rpc_ledger_sha256':sha(RPC_LEDGER)}: raise ValueError('source artifact binding mismatch')
    if manifest.get('new_proposer_sha256')!=sha(pathlib.Path(__file__)): raise ValueError('new proposer source SHA mismatch')
    stage=read_budget_rows(); stage_cu,stage_http=stage_reservations(stage)
    global_cu=sum(int(r.get('cu_reserved',0)) for r in stage)
    journal={r.get('request_id'):r for r in stage}
    for rid,r in rawledger.items():
        j=journal.get(rid)
        if not j or j.get('method')!=r['method'] or j.get('params')!=r['params'] or j.get('request_body_sha256')!=r['request_body_sha256'] or j.get('run')!=r['run_id']: raise ValueError('raw HTTP request does not bind exact stage reservation')
    if manifest.get('stage_reserved_cu')!=stage_cu or manifest.get('stage_reserved_http')!=stage_http: raise ValueError('stage orphan-inclusive budget count mismatch')
    if manifest.get('rpc_cu')!=sum(int(journal[rid]['cu_reserved']) for rid in rawledger) or manifest.get('rpc_requests')!=len(rawledger): raise ValueError('raw RPC counts mismatch')
    if manifest.get('global_cumulative_cu')!=global_cu or manifest.get('global_journal_requests')!=len(stage): raise ValueError('shared global journal totals mismatch')
    expected=build()
    if matrix.get('morpho_math_sources')!=expected.get('morpho_math_sources'): raise ValueError('Morpho source SHA binding mismatch')
    for got,want in zip(matrix['rows'],expected['rows']):
        for field in ('block_number','block_hash','debt_assets_raw','debt_shares_raw','collateral_raw','oracle_price_raw','lltv_wad','accrued_state','proposed_repay','proposed_repay_scenarios','pt_decimals'):
            if got.get(field)!=want.get(field): raise ValueError(f'proposal recomputation mismatch: {field} at {got.get("block_number")}')
        if got.get('cash_output_raw')!='UNKNOWN' or got.get('net_repayment_usd')!='UNKNOWN' or got.get('net_repayment_native')!='UNKNOWN': raise ValueError('unsupported cash/economics value in output')
    if manifest.get('route_metadata_probes')!=probes or manifest.get('actual_quotes')!=0: raise ValueError('metadata/quote count mismatch')
    if manifest.get('net_unknowns_sha256')!=sha(out/'net_unknowns.json') or manifest.get('stdout_sha256')!=sha(out/'stdout.log'): raise ValueError('stdout/net UNKNOWN hash mismatch')
    return {'rows':24,'rpc_requests':len(rawledger),'rpc_cu':manifest['rpc_cu'],'stage_reserved_http':stage_http,'stage_reserved_cu':stage_cu,'route_metadata_probes':probes,'actual_quotes':0,'matrix_sha256':sha(matrix_path)}

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--offline-audit',action='store_true'); ap.add_argument('--out',type=pathlib.Path,default=REPAIR_OUT); a=ap.parse_args()
    if a.offline_audit:
        print(json.dumps({'status':'OFFLINE_AUDIT_OK',**audit_saved(a.out)},sort_keys=True)); return
    if a.out.exists(): raise SystemExit('OUTPUT_EXISTS; choose a new sibling path, existing artifacts are immutable')
    result=build(); legacy=checked_json(OUT/'route_matrix.json')
    result['source_artifact_bindings']={'legacy_proposal_sha256':sha(OUT/'route_matrix.json'),'legacy_manifest_sha256':sha(OUT/'manifest.json'),'legacy_rpc_ledger_sha256':sha(RPC_LEDGER)}
    # The first run already captured four metadata blocks. Reuse those immutable exact-block
    # responses; this repair performs no RPC and binds every decoded value to its raw JSON-RPC row.
    result['historical_market_probe']=legacy.get('historical_market_probe',{})
    meta_by_key={(int(r['block_number']),r['loan_symbol']):r for r in legacy['rows']}
    for row in result['rows']:
        prior=meta_by_key.get((row['block_number'],row['loan_symbol']))
        if prior:
            for key in ('route_classification','route_reason','market_address','candidate_market_address','sy_address','yt_address','underlying_address','sy_asset_address','sy_asset_decimals','sy_redeem_tokens','loan_asset_directly_redeemable','market_expiry','metadata_probe_blocks','metadata_same_block_verified'):
                if key in prior: row[key]=prior[key]
    metadata_count=validate_market_probes(result,OUT/'rpc_ledger.jsonl')
    if metadata_count!=4: raise ValueError('frozen metadata probe count mismatch')
    a.out.mkdir(parents=True,exist_ok=False)
    (a.out/'rpc_ledger.jsonl').write_bytes(RPC_LEDGER.read_bytes())
    p=a.out/'route_matrix.json'; p.write_text(json.dumps(result,indent=2)+'\n')
    (a.out/'input_bindings.json').write_text(json.dumps(result['input_bindings'],indent=2)+'\n')
    net=a.out/'net_unknowns.json'; net.write_text(json.dumps([{'event_key':r['event_key'],'block_number':r['block_number'],'cash_output_raw':r['cash_output_raw'],'net_repayment_native':r['net_repayment_native'],'net_repayment_usd':r['net_repayment_usd'],'fee_costs':r['fee_costs'],'causality':r['causality'],'reason':r['route_reason']} for r in result['rows']],indent=2)+'\n')
    outledger=verify_ledger(a.out/'rpc_ledger.jsonl'); jrows=read_budget_rows(); stage_cu,stage_http=stage_reservations(jrows)
    manifest={'matrix_sha256':sha(p),'bindings_sha256':sha(a.out/'input_bindings.json'),'net_unknowns_sha256':sha(net),'rows':24,'actual_quotes':0,'route_metadata_probes':metadata_count,'rpc_ledger_sha256':sha(a.out/'rpc_ledger.jsonl'),'rpc_requests':len(outledger),'rpc_cu':sum(int(j.get('cu_reserved',0)) for rid in outledger if (j:=next((x for x in jrows if x.get('request_id')==rid),None))), 'stage_reserved_cu':stage_cu,'stage_reserved_http':stage_http,'global_cumulative_cu':sum(int(r.get('cu_reserved',0)) for r in jrows),'global_journal_requests':len(jrows),'legacy_proposal_sha256':sha(OUT/'route_matrix.json'),'legacy_rpc_ledger_sha256':sha(RPC_LEDGER),'new_proposer_sha256':sha(pathlib.Path(__file__))}
    stdout=json.dumps({'status':'REPAIR_OUTPUT_WRITTEN','output':str(a.out),'rows':24,'route_metadata_probes':metadata_count,'actual_quotes':0,'rpc_requests':manifest['rpc_requests'],'rpc_cu':manifest['rpc_cu'],'stage_reserved_http':stage_http,'stage_reserved_cu':stage_cu},sort_keys=True)+'\n'
    (a.out/'stdout.log').write_text(stdout); manifest['stdout_sha256']=sha(a.out/'stdout.log')
    (a.out/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    print(stdout,end='')

if __name__=='__main__': main()
