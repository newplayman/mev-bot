#!/usr/bin/env python3
"""Bounded, evidence-bound historical Pendle PT cash quote probe."""
from __future__ import annotations

import argparse, base64, datetime as dt, fcntl, hashlib, json, os, pathlib, re, time, urllib.error, urllib.request
from eth_utils import keccak

MATRIX = pathlib.Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/gaq_pt_route/out/repair-out/route_matrix.json')
OUT = pathlib.Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/gaq2_historical_cash_quote/out')
BUDGET = pathlib.Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/ga-key2-budget/journal.jsonl')
RUN = 'gaq-pt-route-quote2-smoke'
PREFIX = 'gaq-pt-route-quote2-'
ROUTER = '0x263833d47eA3fA4a30f269323aba6a107f9eB14C'
PT = '0xeCfaFdC7741323a945A163ed068B5a3C43483957'
SY = '0x9487bd5a3b16ecb5f3184453e3ee75b800141648'
REUSD = '0x5086bf358635b81d8c47c66d1c8b9e567db70c72'
USDC = '0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48'
USDT = '0xdAC17F958D2ee523a2206206994597C13D831ec7'
COST = {'eth_call': 26, 'eth_getCode': 1000, 'eth_getBlockByNumber': 16, 'eth_getLogs': 75}

def sha(b: bytes) -> str: return hashlib.sha256(b).hexdigest()
def word(n: int) -> str: return f'{n:064x}'
def addrword(a: str) -> str: return a.lower().removeprefix('0x').rjust(64, '0')
def selector(sig: str) -> str: return '0x' + keccak(text=sig)[:4].hex()
def write_json(p: pathlib.Path, x) -> None: p.write_text(json.dumps(x, indent=2, sort_keys=True) + '\n')

def selected_rows():
    matrix = json.loads(MATRIX.read_text())
    chosen=[]
    for sym in ('USDC','USDT'):
        candidates=[r for r in matrix['rows'] if r['loan_symbol']==sym and r.get('metadata_same_block_verified') is True and r.get('market_address')]
        if not candidates: raise ValueError('no exact-block metadata-verified state')
        r=min(candidates,key=lambda x:int(x['block_number']))
        if r['pt_address'].lower()!=PT.lower() or r['sy_address'].lower()!=SY.lower(): raise ValueError('PT/SY identity mismatch')
        chosen.append(r)
    return matrix,chosen

def decode_words(raw: str, expected_words: int) -> list[int]:
    if not isinstance(raw,str) or not raw.startswith('0x') or len(raw)!=2+64*expected_words: raise ValueError('ABI return length mismatch')
    return [int(raw[2+i*64:2+(i+1)*64],16) for i in range(expected_words)]

def reconstruct_pt_quote(row: dict, response: dict, amount: int, state: dict, decimals: dict, abi_sha: str) -> dict:
    sig=selector('swapExactPtForSyStatic(address,uint256)')
    block=int(state['block_number'])
    quote={'amount_in_raw':str(amount),'block_number':block,'block_hash':state['block_hash'],'input_token':PT,'output_token':SY,'input_decimals':decimals['PT'],'output_decimals':decimals['SY'],'fee_included':True,'request_id':row['request_id'],'selector':sig,'ABI_source_sha256':abi_sha,'status':'UNKNOWN'}
    if 'error' in response:
        quote.update({'reason':'RPC revert/empty result; full raw response retained','rpc_error':response['error']})
        return quote
    raw=response.get('result')
    if not isinstance(raw,str) or raw in ('','0x'):
        quote.update({'reason':'RPC revert/empty result; full raw response retained','rpc_error':row.get('error')})
        return quote
    try:
        net,fee,impact,exchange=decode_words(raw,4)
        if net<=0: raise ValueError('non-positive quoted output')
    except ValueError as e:
        quote['reason']=str(e)
        return quote
    quote.update({'status':'PROVEN_VIEW_QUOTE','amount_out_raw':str(net),'fee_raw':str(fee),'price_impact_raw':str(impact),'exchange_rate_after_raw':str(exchange)})
    return quote

def validate_binding(*, expected_block: int, actual_block: int, expected_token: str, actual_token: str, raw: str, expected_words: int) -> list[int]:
    if expected_block!=actual_block: raise ValueError('block mismatch')
    if expected_token.lower()!=actual_token.lower(): raise ValueError('token mismatch')
    return decode_words(raw,expected_words)

def validate_rpc_evidence(req: dict, resp: dict, journal: dict, row: dict) -> None:
    if req.get('id')!=row.get('request_id') or (resp and resp.get('id')!=req.get('id')): raise ValueError('RPC id mismatch')
    if req.get('method')!=row.get('method') or req.get('params')!=row.get('params'): raise ValueError('RPC params mismatch')
    if journal.get('request_id')!=row.get('reservation_id') or journal.get('request_body_sha256')!=row.get('request_body_sha256'): raise ValueError('orphan budget reservation')

def reserve(method, params, reqid):
    cost=COST[method]
    with BUDGET.open('a+') as f:
        fcntl.flock(f.fileno(),fcntl.LOCK_EX); f.seek(0); rows=[json.loads(x) for x in f if x.strip()]
        total=sum(int(x.get('cu_reserved',0)) for x in rows); gaq=sum(int(x.get('cu_reserved',0)) for x in rows if str(x.get('run','')).startswith('gaq-pt-route-'))
        new=sum(int(x.get('cu_reserved',0)) for x in rows if str(x.get('run','')).startswith(PREFIX)); nreq=sum(1 for x in rows if str(x.get('run','')).startswith(PREFIX))
        if total+cost>800000 or gaq+cost>50000 or new+cost>20000 or nreq+1>200: raise RuntimeError('BUDGET_STOP')
        if any(x.get('request_id')==reqid for x in rows): raise RuntimeError('DUPLICATE_REQUEST_ID')
        stamps=[x.get('dispatch_utc') or x.get('utc') for x in rows if x.get('dispatch_utc') or x.get('utc')]
        if stamps:
            elapsed=(dt.datetime.now(dt.timezone.utc)-dt.datetime.fromisoformat(stamps[-1].replace('Z','+00:00'))).total_seconds()
            if elapsed<1: time.sleep(1-elapsed)
        stamp=dt.datetime.now(dt.timezone.utc).isoformat()
        req={'jsonrpc':'2.0','id':reqid,'method':method,'params':params}; payload=json.dumps(req,separators=(',',':')).encode()
        row={'utc':stamp,'dispatch_utc':stamp,'run':RUN,'request_id':reqid,'method':method,'params':params,'request_body_sha256':sha(payload),'cu_reserved':cost,'cumulative_cu_reserved':total+cost}
        f.seek(0,os.SEEK_END); f.write(json.dumps(row)+'\n'); f.flush(); os.fsync(f.fileno()); fcntl.flock(f.fileno(),fcntl.LOCK_UN)
    return payload,row

def rpc(method,params,n):
    raw=os.environ.get('STATE_RPC_URL','')
    if not raw: raise RuntimeError('STATE_RPC_URL_MISSING')
    secret=raw.rstrip('/').rsplit('/',1)[-1]
    provider=os.environ.get('GA_RPC_PROVIDER','alchemy').lower()
    if provider=='alchemy': url=os.environ.get('GA_RPC_ENDPOINT','https://eth-mainnet.g.alchemy.com/v2').rstrip('/')+'/'+secret
    elif provider=='custom':
        endpoint=os.environ.get('GA_RPC_ENDPOINT','').rstrip('/')
        if not endpoint.startswith(('https://','http://')): raise RuntimeError('CUSTOM_RPC_ENDPOINT_MISSING')
        url=endpoint+'/'+secret
    else: raise RuntimeError('RPC_PROVIDER_NOT_ALLOWED')
    reqid=f'{RUN}-{n:04d}'; payload,res=reserve(method,params,reqid)
    body=b''; status=None; error=None
    try:
        with urllib.request.urlopen(urllib.request.Request(url,data=payload,headers={'content-type':'application/json'},method='POST'),timeout=20) as response: status=response.status; body=response.read()
    except urllib.error.HTTPError as e: status=e.code; body=e.read(); error='HTTP_ERROR'
    except Exception as e: error=type(e).__name__
    if secret and secret.encode() in body: body=b''; error='SECRET_BODY_UNVERIFIABLE'
    rawreq=payload
    (OUT/'rpc_raw').mkdir(parents=True,exist_ok=True)
    (OUT/'rpc_raw'/f'{reqid}.request').write_bytes(rawreq); (OUT/'rpc_raw'/f'{reqid}.response').write_bytes(body)
    obj=json.loads(body) if body else {}
    row={'request_id':reqid,'reservation_id':reqid,'run_id':RUN,'method':method,'params':params,'request_body_sha256':sha(rawreq),'response_body_sha256':sha(body),'http_status':status,'response_id':obj.get('id'),'error':error or obj.get('error'),'raw_request_file':f'rpc_raw/{reqid}.request','raw_response_file':f'rpc_raw/{reqid}.response','cu_reserved':res['cu_reserved'],'endpoint':'https://eth-mainnet.g.alchemy.com/v2/***'}
    with (OUT/'rpc_ledger.jsonl').open('a') as f: f.write(json.dumps(row)+'\n'); f.flush(); os.fsync(f.fileno())
    if status==429 or b'rate limit' in body.lower() or b'too many requests' in body.lower(): raise RuntimeError('RATE_LIMIT_STOP')
    if obj.get('id')!=reqid: raise RuntimeError('RESPONSE_ID_MISMATCH')
    if obj.get('error'): return None,row
    return obj.get('result'),row

def audit(out=OUT):
    matrix,chosen=selected_rows(); manifest=json.loads((out/'manifest.json').read_text())
    if sha(MATRIX.read_bytes())!=manifest['input_sha256']: raise ValueError('input SHA mismatch')
    for rel,h in manifest['official_source_sha256'].items():
        if sha((out/rel).read_bytes())!=h: raise ValueError('official source SHA mismatch')
    for line in (out/'http_ledger.jsonl').read_text().splitlines():
        hrow=json.loads(line); filename=hrow.get('body_file')
        if not filename:
            filename='github-tree.json' if '/git/trees/' in hrow['url'] else hrow['url'].split('/')[-1]
        body=(out/filename).read_bytes()
        if sha(body)!=hrow['body_sha256'] or len(body)!=hrow['bytes']: raise ValueError('official HTTP raw body mismatch')
    if len((out/'http_ledger.jsonl').read_text().splitlines())>50: raise ValueError('official HTTP budget exceeded')
    if manifest.get('http_ledger_sha256')!=sha((out/'http_ledger.jsonl').read_bytes()): raise ValueError('official HTTP ledger SHA mismatch')
    ledger=[json.loads(x) for x in (out/'rpc_ledger.jsonl').read_text().splitlines() if x.strip()]
    if manifest.get('rpc_ledger_sha256')!=sha((out/'rpc_ledger.jsonl').read_bytes()): raise ValueError('RPC ledger SHA mismatch')
    raw_files={str(p.relative_to(out)):sha(p.read_bytes()) for p in sorted((out/'rpc_raw').glob('*'))}
    if raw_files!=manifest.get('raw_rpc_sha256'): raise ValueError('raw RPC manifest SHA mismatch')
    journal=[json.loads(x) for x in BUDGET.read_text().splitlines() if x.strip()]
    byid={r['request_id']:r for r in ledger}
    if len(byid)!=len(ledger): raise ValueError('duplicate RPC request id')
    responses={}
    for r in ledger:
        req=(out/r['raw_request_file']).read_bytes(); resp=(out/r['raw_response_file']).read_bytes()
        if sha(req)!=r['request_body_sha256'] or sha(resp)!=r['response_body_sha256']: raise ValueError('raw SHA mismatch')
        matches=[x for x in journal if x.get('request_id')==r['reservation_id'] and x.get('request_body_sha256')==r['request_body_sha256']]
        if len(matches)!=1: raise ValueError('orphan/ambiguous budget reservation')
        j=matches[0]
        if j.get('run')!=RUN or j.get('method')!=r['method'] or j.get('params')!=r['params']: raise ValueError('orphan/mismatched reservation')
        q=json.loads(req)
        if q.get('jsonrpc')!='2.0': raise ValueError('RPC request version mismatch')
        ans=json.loads(resp) if resp else {}
        validate_rpc_evidence(q,ans,j,r)
        if r['http_status']!=200: raise ValueError('non-200 RPC response retained')
        if not resp or ans.get('id')!=r['request_id'] or ('error' in ans)==('result' in ans): raise ValueError('RPC response must contain matching id and exactly one result/error')
        if ('error' in ans) and not isinstance(ans['error'],dict): raise ValueError('malformed RPC error')
        responses[r['request_id']]=ans
        if r['method'] not in COST or r['cu_reserved']!=COST[r['method']]: raise ValueError('RPC method/cost mismatch')
        if int(r['params'][-1],16) not in {int(x['block_number']) for x in chosen}: raise ValueError('RPC block not in selected exact blocks')
    results=json.loads((out/'quotes.json').read_text())
    byblock={int(r['block_number']):r for r in chosen}
    if len(results.get('blocks',[]))!=2: raise ValueError('selected block coverage mismatch')
    source=json.loads((out/'1-core.json').read_text())
    if source.get('routerStatic','').lower()!=ROUTER.lower() or manifest.get('deployment_address_pointer')!='$.routerStatic': raise ValueError('StaticRouter deployment pointer/address mismatch')
    core=(out/'IPActionMarketCoreStatic.sol').read_text()
    syabi=(out/'IStandardizedYield.sol').read_text()
    if not re.search(r'function\s+swapExactPtForSyStatic\s*\(\s*address\s+\w+\s*,\s*uint256\s+\w+\s*\).*?returns\s*\(\s*uint256\s+\w+\s*,\s*uint256\s+\w+\s*,\s*uint256\s+\w+\s*,\s*uint256\s+\w+\s*\)',core,re.S): raise ValueError('Pendle official four-word quote ABI signature missing')
    if not re.search(r'function\s+previewRedeem\s*\(\s*address\s+\w+\s*,\s*uint256\s+\w+\s*\).*?returns\s*\(\s*uint256\s+\w+\s*\)',syabi,re.S): raise ValueError('Pendle official SY preview ABI missing')
    size_count=0
    if [int(x['block_number']) for x in results['blocks']]!=[int(x['block_number']) for x in chosen]: raise ValueError('selected earliest block order/coverage mismatch')
    for item in results['blocks']:
        state=byblock[int(item['block_number'])]
        if item['block_hash']!=state['block_hash'] or item.get('block_hash_source')!='accepted_input_metadata': raise ValueError('block hash mismatch/source mismatch')
        if item['pt_address'].lower()!=PT.lower() or item['sy_address'].lower()!=SY.lower(): raise ValueError('token mismatch')
        block=int(item['block_number']); tag=hex(block); expected_scenarios=state['proposed_repay_scenarios']
        if len(item.get('pt_to_sy_quotes',[]))!=3 or len(expected_scenarios)!=3: raise ValueError('six-size scenario coverage mismatch')
        if item.get('loan_symbol')!=state['loan_symbol'] or item.get('loan_address','').lower()!=state['loan_address'].lower() or item.get('market_address','').lower()!=state['market_address'].lower(): raise ValueError('frozen market/loan binding mismatch')
        if int(item.get('router_code_bytes',-1))<=0: raise ValueError('historical router code absent')
        codeid=item.get('router_code_request_id'); coderow=byid.get(codeid)
        if not coderow or coderow['method']!='eth_getCode' or coderow['params']!=[ROUTER,tag]: raise ValueError('router code request binding missing')
        code=responses[codeid].get('result')
        if not isinstance(code,str) or code=='0x' or (len(code)-2)//2!=int(item['router_code_bytes']): raise ValueError('router code response mismatch')
        if item.get('router_code_sha256')!=sha(bytes.fromhex(code[2:])): raise ValueError('router code SHA is not bound to original raw response')
        expected_decimals={'PT':PT,'SY':SY,'reUSD':REUSD,state['loan_symbol']:state['loan_address']}
        for name,token in expected_decimals.items():
            d=item.get('token_decimals',{}).get(name)
            drid=item.get('token_decimals_request_ids',{}).get(name); dr=byid.get(drid)
            if not dr or dr['method']!='eth_call' or dr['params']!=[{'to':token,'data':'0x313ce567'},tag]: raise ValueError('decimal raw call missing or target/selector/block mismatch')
            ans=responses[dr['request_id']]
            if 'error' in ans or not isinstance(ans.get('result'),str) or len(ans['result'])!=66: raise ValueError('decimal response not successful ABI word')
            actual=int(ans['result'],16)
            if d!=actual or item.get('token_decimals',{}).get(name)!=actual: raise ValueError('decimal output not bound to raw token response')
        if item.get('pt_decimals')!=item['token_decimals']['PT'] or item.get('sy_decimals')!=item['token_decimals']['SY'] or item.get('reusd_decimals')!=item['token_decimals']['reUSD']: raise ValueError('summary decimals mismatch')
        sig=selector('swapExactPtForSyStatic(address,uint256)')
        smoke=item.get('smoke_quote',{}); smid=smoke.get('request_id'); sr=byid.get(smid)
        if not sr: raise ValueError('smoke request missing')
        sdata=sr['params'][0].get('data','')
        if sr['method']!='eth_call' or sr['params'][-1]!=tag or sr['params'][0].get('to','').lower()!=ROUTER.lower() or sdata[:10].lower()!=sig.lower() or sdata[10:74].lower()!=addrword(state['market_address']) or int(sdata[74:138],16)!=1_000_000: raise ValueError('smoke calldata binding mismatch')
        sans=responses[smid]
        expected_smoke=reconstruct_pt_quote(sr,sans,1_000_000,state,item['token_decimals'],sha((out/'IPActionMarketCoreStatic.sol').read_bytes()))
        if smoke!=expected_smoke: raise ValueError('smoke four-word response/output mismatch')
        for q,scenario in zip(item['pt_to_sy_quotes'],expected_scenarios):
            size_count+=1
            amount=int(scenario['proposed_seized_raw'])
            if int(q.get('amount_in_raw',-1))!=amount: raise ValueError('scenario amount not bound to frozen seized_raw')
            rawrow=byid.get(q.get('request_id'))
            if not rawrow or rawrow['method']!='eth_call' or rawrow['params'][-1]!=tag: raise ValueError('quote raw request/block missing')
            call=rawrow['params'][0]; data=call.get('data','')
            if call.get('to','').lower()!=ROUTER.lower() or data[:10].lower()!=sig.lower() or data[10:74].lower()!=addrword(state['market_address']) or int(data[74:138],16)!=amount: raise ValueError('quote target/ABI/market/size mismatch')
            ans=responses[rawrow['request_id']]
            expected_quote=reconstruct_pt_quote(rawrow,ans,amount,state,item['token_decimals'],sha((out/'IPActionMarketCoreStatic.sol').read_bytes()))
            if q!=expected_quote: raise ValueError('quote response/output/token/fee/ABI binding mismatch')
        for q in item.get('sy_to_reusd_quotes',[]):
            rid=q.get('request_id')
            if rid:
                rawrow=byid.get(rid)
                if not rawrow or rawrow['method']!='eth_call' or rawrow['params'][-1]!=hex(int(item['block_number'])): raise ValueError('SY redeem request/block mismatch')
                call=rawrow['params'][0]; data=call.get('data','')
                if call.get('to','').lower()!=SY.lower() or data[:10].lower()!=selector('previewRedeem(address,uint256)').lower() or data[10:74].lower()!=addrword(REUSD) or int(data[74:138],16)!=int(q['input_raw']): raise ValueError('SY redeem token/amount mismatch')
    if size_count!=6: raise ValueError('expected exactly six frozen size quotes')
    if results.get('cash_quote_status')!='UNKNOWN' or results.get('economic_gate')!='ECONOMICS_WAITING_FOR_CASH_QUOTE': raise ValueError('unknown cash route cannot be promoted to net cash')
    placeholders=sum(q.get('status')!='PROVEN_VIEW_QUOTE' for b in results['blocks'] for q in b['pt_to_sy_quotes'])
    for b in results['blocks']:
        state=byblock[int(b['block_number'])]
        for q in b.get('sy_to_reusd_quotes',[]):
            expected={'status':'UNKNOWN','input_token':SY,'input_raw':'UNKNOWN','input_decimals':b['token_decimals']['SY'],'output_token':REUSD,'output_raw':'UNKNOWN','output_decimals':b['token_decimals']['reUSD'],'block_number':int(b['block_number']),'block_hash':state['block_hash'],'fee_included':'UNKNOWN','reason':'upstream PT-to-SY exact-size output unavailable; no downstream call made'}
            if q!=expected: raise ValueError('downstream placeholders must remain UNKNOWN without upstream amount')
        expected_cash={'status':'UNKNOWN','input_token':REUSD,'input_raw':'UNKNOWN','input_decimals':b['token_decimals']['reUSD'],'output_token':state['loan_address'],'output_raw':'UNKNOWN','output_decimals':b['token_decimals'][state['loan_symbol']],'block_number':int(b['block_number']),'block_hash':state['block_hash'],'fee_included':'UNKNOWN','reason':'no bounded exact-block DEX route/view quote evidence'}
        if b.get('reusd_to_cash')!=expected_cash: raise ValueError('unsupported final cash leg output')
        if b.get('sy_to_reusd')!={'status':'UNKNOWN','method':'IStandardizedYield.previewRedeem(address,uint256)','fee_included':'unknown beyond SY quote fee'}: raise ValueError('SY route summary must remain UNKNOWN')
        if b.get('fees')!='Pendle fee reported only if full-size PT-to-SY view succeeds; later fees UNKNOWN': raise ValueError('fee statement mismatch')
    if any(b.get('net_cash_raw')!='UNKNOWN' or b.get('reusd_to_cash',{}).get('status')!='UNKNOWN' or b.get('reusd_to_cash',{}).get('input_raw')!='UNKNOWN' or b.get('reusd_to_cash',{}).get('output_raw')!='UNKNOWN' for b in results['blocks']): raise ValueError('incomplete route cannot contain net cash amount')
    stdout=json.loads((out/'stdout.json').read_text())
    smoke_successes=sum(b['smoke_quote'].get('status')=='PROVEN_VIEW_QUOTE' for b in results['blocks'])
    size_successes=sum(q.get('status')=='PROVEN_VIEW_QUOTE' for b in results['blocks'] for q in b['pt_to_sy_quotes'])
    if stdout.get('size_placeholders')!=placeholders or stdout.get('successful_size_quotes')!=size_successes or stdout.get('smoke_quotes')!=smoke_successes or stdout.get('actual_calls')!=len(ledger) or stdout.get('rpc_requests')!=len(ledger) or stdout.get('blocks')!=2 or stdout.get('scenario_quotes')!=6 or stdout.get('sy_redeem_placeholders')!=6: raise ValueError('stdout call/placeholder accounting mismatch')
    if sha(pathlib.Path(__file__).read_bytes())!=manifest.get('code_sha256'): raise ValueError('code SHA mismatch')
    for name,digest in manifest.get('output_sha256',{}).items():
        if sha((out/name).read_bytes())!=digest: raise ValueError('output SHA mismatch')
    journal_rows=[json.loads(x) for x in BUDGET.read_text().splitlines() if x.strip()]
    if sum(int(x.get('cu_reserved',0)) for x in journal_rows if str(x.get('run','')).startswith(PREFIX))>20000: raise ValueError('task CU cap exceeded')
    if sum(1 for x in journal_rows if str(x.get('run','')).startswith(PREFIX))>200: raise ValueError('task RPC cap exceeded')
    if sum(int(x.get('cu_reserved',0)) for x in journal_rows if str(x.get('run','')).startswith('gaq-pt-route-'))>50000: raise ValueError('series CU cap exceeded')
    if sum(1 for x in journal_rows if str(x.get('run','')).startswith('gaq-pt-route-'))>1000: raise ValueError('series HTTP cap exceeded')
    if sum(int(x.get('cu_reserved',0)) for x in journal_rows)>800000: raise ValueError('global CU cap exceeded')
    placeholders=sum(q.get('status')!='PROVEN_VIEW_QUOTE' for b in results['blocks'] for q in b.get('pt_to_sy_quotes',[]))
    return {'status':'OFFLINE_AUDIT_OK','rpc_requests':len(ledger),'rows':len(results['blocks']),'size_placeholders':placeholders,'actual_calls':len(ledger),'successful_size_quotes':sum(q.get('status')=='PROVEN_VIEW_QUOTE' for b in results['blocks'] for q in b['pt_to_sy_quotes'])}

def finalize(out=OUT):
    mp=out/'manifest.json'; manifest=json.loads(mp.read_text()); manifest['code_sha256']=sha(pathlib.Path(__file__).read_bytes())
    manifest['http_ledger_sha256']=sha((out/'http_ledger.jsonl').read_bytes()); manifest['rpc_ledger_sha256']=sha((out/'rpc_ledger.jsonl').read_bytes())
    manifest['output_sha256']={n:sha((out/n).read_bytes()) for n in ('quotes.json','rpc_ledger.jsonl','http_ledger.jsonl')}
    manifest['raw_rpc_sha256']={str(p.relative_to(out)):sha(p.read_bytes()) for p in sorted((out/'rpc_raw').glob('*'))}
    summary=json.loads((out/'stdout.json').read_text()); summary['rpc_ledger_sha256']=manifest['rpc_ledger_sha256']; summary['quotes_sha256']=manifest['output_sha256']['quotes.json']
    write_json(out/'stdout.json',summary); manifest['output_sha256']['stdout.json']=sha((out/'stdout.json').read_bytes()); write_json(mp,manifest)

def rebuild_from_raw(out=OUT):
    matrix,chosen=selected_rows(); ledger=[json.loads(x) for x in (out/'rpc_ledger.jsonl').read_text().splitlines() if x.strip()]
    def answer(row):
        b=(out/row['raw_response_file']).read_bytes()
        if not b: return None,None
        obj=json.loads(b)
        if obj.get('id')!=row['request_id'] or ('error' in obj)==('result' in obj): return None,{'message':'invalid response envelope'}
        return obj.get('result'),obj.get('error')
    def find_call(block,to,data):
        matches=[r for r in ledger if r['method']=='eth_call' and int(r['params'][-1],16)==block and r['params'][0].get('to','').lower()==to.lower() and r['params'][0].get('data','').lower()==data.lower()]
        return matches[-1] if matches else None
    blocks=[]; psig=selector('swapExactPtForSyStatic(address,uint256)'); rsig=selector('previewRedeem(address,uint256)')
    for state in chosen:
        block=int(state['block_number']); tag=hex(block); codes=[r for r in ledger if r['method']=='eth_getCode' and r['params'][0].lower()==ROUTER.lower() and int(r['params'][-1],16)==block]
        if len(codes)!=1: raise ValueError('expected one exact-block router code raw')
        code_row=codes[0]; code,_=answer(code_row); decimals={}; decimal_ids={}
        for name,token in [('PT',PT),('SY',SY),('reUSD',REUSD),(state['loan_symbol'],state['loan_address'])]:
            r=find_call(block,token,'0x313ce567'); val,_=answer(r) if r else (None,None); decimal_ids[name]=r['request_id'] if r else None; decimals[name]=int(val,16) if val and len(val)==66 else 'UNKNOWN'
        def parse_quote(row,amount):
            raw,err=answer(row) if row else (None,None); q={'amount_in_raw':str(amount),'block_number':block,'block_hash':state['block_hash'],'input_token':PT,'output_token':SY,'input_decimals':decimals['PT'],'output_decimals':decimals['SY'],'fee_included':True,'request_id':row['request_id'] if row else None,'selector':psig,'ABI_source_sha256':sha((out/'IPActionMarketCoreStatic.sol').read_bytes()),'status':'UNKNOWN'}
            if isinstance(raw,str) and raw not in ('','0x'):
                try:
                    net,fee,impact,exchange=decode_words(raw,4)
                    if net<=0: raise ValueError('non-positive quoted output')
                    q.update({'status':'PROVEN_VIEW_QUOTE','amount_out_raw':str(net),'fee_raw':str(fee),'price_impact_raw':str(impact),'exchange_rate_after_raw':str(exchange)})
                except ValueError as e: q['reason']=str(e)
            else: q.update({'reason':'RPC revert/empty result; full raw response retained','rpc_error':err or (row or {}).get('error')})
            return q
        smoke_data=psig+addrword(state['market_address'])+word(1_000_000); smoke_row=find_call(block,ROUTER,smoke_data)
        smoke=parse_quote(smoke_row,1_000_000)
        scenarios=[]
        for s in state['proposed_repay_scenarios']:
            amount=int(s['proposed_seized_raw']); row=find_call(block,ROUTER,psig+addrword(state['market_address'])+word(amount)); scenarios.append(parse_quote(row,amount))
        previews=[]
        for q in scenarios:
            if q['status']!='PROVEN_VIEW_QUOTE': previews.append({'status':'UNKNOWN','input_token':SY,'input_raw':'UNKNOWN','input_decimals':decimals['SY'],'output_token':REUSD,'output_raw':'UNKNOWN','output_decimals':decimals['reUSD'],'block_number':block,'block_hash':state['block_hash'],'fee_included':'UNKNOWN','reason':'upstream PT-to-SY exact-size output unavailable; no downstream call made'}); continue
            data=rsig+addrword(REUSD)+word(int(q['amount_out_raw'])); row=find_call(block,SY,data); raw,err=answer(row) if row else (None,None)
            item={'input_token':SY,'input_raw':q['amount_out_raw'],'input_decimals':decimals['SY'],'output_token':REUSD,'output_decimals':decimals['reUSD'],'block_number':block,'block_hash':state['block_hash'],'request_id':row['request_id'] if row else None,'selector':rsig,'ABI_source_sha256':sha((out/'IStandardizedYield.sol').read_bytes()),'fee_included':'previewRedeem output; separate fee not established','status':'UNKNOWN'}
            if isinstance(raw,str) and raw!='0x' and len(raw)==66 and int(raw,16)>0: item.update({'status':'PROVEN_VIEW_QUOTE','output_raw':str(int(raw,16))})
            else: item.update({'reason':'RPC revert/empty result; full raw response retained','rpc_error':err or (row or {}).get('error')})
            previews.append(item)
        blocks.append({'block_number':block,'block_hash':state['block_hash'],'block_hash_source':'accepted_input_metadata','loan_symbol':state['loan_symbol'],'loan_address':state['loan_address'],'market_address':state['market_address'],'pt_address':PT,'pt_decimals':decimals['PT'],'sy_address':SY,'sy_decimals':decimals['SY'],'reusd_address':REUSD,'reusd_decimals':decimals['reUSD'],'router_static':ROUTER,'router_code_bytes':max(0,(len(code)-2)//2) if code else 0,'router_code_sha256':sha(bytes.fromhex(code[2:])) if code and code!='0x' else None,'router_code_request_id':code_row['request_id'],'smoke_quote':smoke,'token_decimals':decimals,'token_decimals_request_ids':decimal_ids,'pt_to_sy_quotes':scenarios,'sy_to_reusd_quotes':previews,'sy_to_reusd':{'status':'UNKNOWN' if any(q['status']!='PROVEN_VIEW_QUOTE' for q in previews) else 'PROVEN_VIEW_QUOTE','method':'IStandardizedYield.previewRedeem(address,uint256)','fee_included':'unknown beyond SY quote fee'},'reusd_to_cash':{'status':'UNKNOWN','input_token':REUSD,'input_raw':'UNKNOWN','input_decimals':decimals['reUSD'],'output_token':state['loan_address'],'output_raw':'UNKNOWN','output_decimals':decimals[state['loan_symbol']],'block_number':block,'block_hash':state['block_hash'],'fee_included':'UNKNOWN','reason':'no bounded exact-block DEX route/view quote evidence'},'net_cash_raw':'UNKNOWN','fees':'Pendle fee reported only if full-size PT-to-SY view succeeds; later fees UNKNOWN'})
    write_json(out/'quotes.json',{'schema':'gaq2-cash-quotes-v1','blocks':blocks,'cash_quote_status':'UNKNOWN','economic_gate':'ECONOMICS_WAITING_FOR_CASH_QUOTE','limitations':['Quotes do not prove liquidation winner or capture rate.','No oracle, peg, or API directory price is used.']})
    write_json(out/'stdout.json',{'status':'RAW_REBUILT','blocks':2,'scenario_quotes':6,'size_placeholders':sum(q['status']!='PROVEN_VIEW_QUOTE' for b in blocks for q in b['pt_to_sy_quotes']),'actual_calls':len(ledger),'successful_size_quotes':sum(q['status']=='PROVEN_VIEW_QUOTE' for b in blocks for q in b['pt_to_sy_quotes']),'smoke_quotes':sum(x['smoke_quote']['status']=='PROVEN_VIEW_QUOTE' for x in blocks),'sy_redeem_placeholders':sum(len(x['sy_to_reusd_quotes']) for x in blocks),'rpc_requests':len(ledger)})
    manifest=json.loads((out/'manifest.json').read_text()); manifest['deployment_address_pointer']='$.routerStatic'; write_json(out/'manifest.json',manifest)
    finalize(out)

def collect(smoke_only=False):
    OUT.mkdir(parents=True,exist_ok=True)
    if (OUT/'rpc_ledger.jsonl').exists(): raise RuntimeError('OUTPUT_EXISTS')
    matrix,chosen=selected_rows(); srcs={n:sha((OUT/n).read_bytes()) for n in ('PendleRouterStatic.sol','IPRouterStatic.sol','IPActionMarketCoreStatic.sol','1-core.json')}
    write_json(OUT/'manifest.json',{'schema':'gaq2-historical-cash-quote-v1','input_sha256':sha(MATRIX.read_bytes()),'official_source_sha256':srcs,'source_urls':json.loads((OUT/'http_ledger.jsonl').read_text().splitlines()[-1]).get('url'),'deployment_address_pointer':'$.routerStatic','run_prefix':PREFIX})
    blocks=[]
    sig='swapExactPtForSyStatic(address,uint256)'; sel=selector(sig)
    for state in chosen:
        block=int(state['block_number']); tag=hex(block); qty=[int(x['proposed_seized_raw']) for x in state['proposed_repay_scenarios']]
        amounts=[1_000_000] if smoke_only else qty
        code,row=rpc('eth_getCode',[ROUTER,tag],len(blocks)*10+1)
        code_ok=bool(code and code!='0x')
        quotes=[]
        if code_ok:
            for i,amount in enumerate(amounts,2):
                calldata=sel+addrword(state['market_address'])+word(amount)
                out,row=rpc('eth_call',[{'to':ROUTER,'data':calldata},tag],len(blocks)*10+i)
                if not out or out=='0x' or len(out)<2+64*4 or (len(out)-2)%64:
                    quotes.append({'amount_in_raw':str(amount),'status':'UNKNOWN','reason':'no complete ABI return'}); continue
                w=[out[2+j:2+j+64] for j in range(0,len(out)-2,64)]
                quotes.append({'amount_in_raw':str(amount),'amount_out_raw':str(int(w[0],16)),'net_sy_fee_raw':str(int(w[1],16)),'price_impact_raw':str(int(w[2],16)),'exchange_rate_after_raw':str(int(w[3],16)),'status':'PROVEN_VIEW_QUOTE','fee_included':True,'decimals':'PT UNKNOWN; SY decimals UNKNOWN','block_number':block,'block_hash':state['block_hash'],'request_id':row['request_id'],'function_signature':sig,'selector':sel,'ABI_source_sha256':srcs['IPActionMarketCoreStatic.sol']})
        else: quotes.append({'status':'UNKNOWN','reason':'StaticRouter had no code at exact historical block'})
        blocks.append({'block_number':block,'block_hash':state['block_hash'],'loan_symbol':state['loan_symbol'],'loan_address':state['loan_address'],'pt_address':PT,'pt_decimals':'UNKNOWN','sy_address':SY,'sy_decimals':'UNKNOWN','reusd_address':REUSD,'reusd_decimals':'UNKNOWN','router_static':ROUTER,'router_code_bytes':max(0,(len(code)-2)//2) if code else 0,'router_code_request_id':row['request_id'],'pt_to_sy_quotes':quotes,'sy_to_reusd':{'status':'UNKNOWN','reason':'no previewRedeem proof was requested in smoke-only run; exact method/ABI/source not yet bound'},'reusd_to_cash':{'status':'UNKNOWN','reason':'no exact-block DEX route and view quote evidence'},'net_cash_raw':'UNKNOWN','fees':'Pendle netSyFee is reported by StaticRouter when quote succeeds; later fees UNKNOWN'})
    result={'schema':'gaq2-cash-quotes-v1','blocks':blocks,'cash_quote_status':'UNKNOWN','economic_gate':'ECONOMICS_WAITING_FOR_CASH_QUOTE','limitations':['Quotes do not prove liquidation winner or capture rate.','No oracle, peg, or API directory price is used.']}
    write_json(OUT/'quotes.json',result)
    summary={'status':'COLLECTED','blocks':len(blocks),'pt_to_sy_calls':sum(len(x['pt_to_sy_quotes']) for x in blocks),'rpc_requests':len([x for x in (OUT/'rpc_ledger.jsonl').read_text().splitlines() if x.strip()]),'rpc_ledger_sha256':sha((OUT/'rpc_ledger.jsonl').read_bytes()),'quotes_sha256':sha((OUT/'quotes.json').read_bytes()),'manifest_sha256':sha((OUT/'manifest.json').read_bytes())}
    write_json(OUT/'stdout.json',summary); print(json.dumps(summary,sort_keys=True))
    finalize()

def collect_scenarios():
    matrix, chosen=selected_rows(); dest=OUT/'quotes.json'; result=json.loads(dest.read_text())
    mp=OUT/'manifest.json'; manifest=json.loads(mp.read_text()); manifest['official_source_sha256']['IStandardizedYield.sol']=sha((OUT/'IStandardizedYield.sol').read_bytes()); manifest['code_sha256']=sha(pathlib.Path(__file__).read_bytes()); write_json(mp,manifest)
    if len(result.get('blocks',[]))!=2: raise ValueError('smoke output block count mismatch')
    sig='swapExactPtForSyStatic(address,uint256)'; sel=selector(sig); prevsel=selector('previewRedeem(address,uint256)')
    ids=[int(json.loads(x)['request_id'].rsplit('-',1)[1]) for x in (OUT/'rpc_ledger.jsonl').read_text().splitlines() if x.strip()]
    idx=max(ids,default=99)+1
    for item,state in zip(result['blocks'],chosen):
        tag=hex(int(state['block_number'])); block=int(state['block_number'])
        if item['block_number']!=block or item['block_hash']!=state['block_hash']: raise ValueError('smoke block binding mismatch')
        decimals={}
        for name,token in [('PT',PT),('SY',SY),('reUSD',REUSD),(state['loan_symbol'],state['loan_address'])]:
            raw,row=rpc('eth_call',[{'to':token,'data':'0x313ce567'},tag],idx); idx+=1
            if not raw or raw=='0x' or len(raw)!=66: decimals[name]='UNKNOWN'
            else: decimals[name]=int(raw,16)
        sizes=[int(x['proposed_seized_raw']) for x in state['proposed_repay_scenarios']]
        full=[]
        for amount in sizes:
            calldata=sel+addrword(state['market_address'])+word(amount)
            raw,row=rpc('eth_call',[{'to':ROUTER,'data':calldata},tag],idx); idx+=1
            q={'amount_in_raw':str(amount),'block_number':block,'block_hash':state['block_hash'],'input_token':PT,'output_token':SY,'input_decimals':decimals['PT'],'output_decimals':decimals['SY'],'fee_included':True,'request_id':row['request_id'],'selector':sel,'ABI_source_sha256':sha((OUT/'IPActionMarketCoreStatic.sol').read_bytes()),'status':'UNKNOWN'}
            if raw and raw!='0x':
                net_sy,fee,impact,exchange=validate_binding(expected_block=block,actual_block=int(row['params'][-1],16),expected_token=PT,actual_token=PT,raw=raw,expected_words=4)
                q.update({'status':'PROVEN_VIEW_QUOTE','amount_out_raw':str(net_sy),'fee_raw':str(fee),'price_impact_raw':str(impact),'exchange_rate_after_raw':str(exchange)})
            else: q.update({'reason':'RPC revert/empty result; raw RPC error retained','rpc_error':row.get('error')})
            full.append(q)
        previews=[]
        for q in full:
            if q['status']!='PROVEN_VIEW_QUOTE': previews.append({'status':'UNKNOWN','reason':'upstream PT-to-SY amount missing'}); continue
            calldata=prevsel+addrword(REUSD)+word(int(q['amount_out_raw']))
            raw,row=rpc('eth_call',[{'to':SY,'data':calldata},tag],idx); idx+=1
            itemp={'input_token':SY,'input_raw':q['amount_out_raw'],'input_decimals':decimals['SY'],'output_token':REUSD,'output_decimals':decimals['reUSD'],'block_number':block,'block_hash':state['block_hash'],'request_id':row['request_id'],'selector':prevsel,'ABI_source_sha256':sha((OUT/'IStandardizedYield.sol').read_bytes()),'fee_included':'SY preview output; protocol fee treatment not separately evidenced','status':'UNKNOWN'}
            if raw and raw!='0x' and len(raw)==66: itemp.update({'status':'PROVEN_VIEW_QUOTE','output_raw':str(int(raw,16))})
            else: itemp['reason']='empty or malformed return'
            previews.append(itemp)
        item['token_decimals']=decimals; item['pt_to_sy_quotes']=full; item['sy_to_reusd_quotes']=previews
        item['sy_to_reusd']={'status':'PROVEN_VIEW_QUOTE' if all(x.get('status')=='PROVEN_VIEW_QUOTE' for x in previews) else 'UNKNOWN','method':'IStandardizedYield.previewRedeem(address,uint256)','fee_included':'unknown for redeemed base token beyond quoted SY amount'}
        item['reusd_to_cash']={'status':'UNKNOWN','reason':'no bounded exact-block DEX route/view quote evidence'}
        item['net_cash_raw']='UNKNOWN'
    result['cash_quote_status']='UNKNOWN'; result['economic_gate']='ECONOMICS_WAITING_FOR_CASH_QUOTE'
    write_json(dest,result)
    summary={'status':'FULL_SCENARIOS_COLLECTED','blocks':len(result['blocks']),'scenario_quotes':sum(len(x['pt_to_sy_quotes']) for x in result['blocks']),'sy_redeem_quotes':sum(len(x['sy_to_reusd_quotes']) for x in result['blocks']),'rpc_requests':len((OUT/'rpc_ledger.jsonl').read_text().splitlines()),'quotes_sha256':sha(dest.read_bytes())}
    write_json(OUT/'stdout.json',summary); print(json.dumps(summary,sort_keys=True))
    finalize()

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--collect',action='store_true'); ap.add_argument('--smoke-only',action='store_true'); ap.add_argument('--continue-scenarios',action='store_true'); ap.add_argument('--rebuild-from-raw',action='store_true'); ap.add_argument('--offline-audit',action='store_true'); ap.add_argument('--out',type=pathlib.Path,default=OUT); a=ap.parse_args()
    if a.offline_audit: print(json.dumps(audit(a.out),sort_keys=True))
    elif a.collect: collect(a.smoke_only)
    elif a.continue_scenarios: collect_scenarios()
    elif a.rebuild_from_raw: rebuild_from_raw(a.out)
    else: ap.error('choose --collect or --offline-audit')
if __name__=='__main__': main()
