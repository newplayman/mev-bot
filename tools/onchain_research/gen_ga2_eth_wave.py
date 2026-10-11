#!/usr/bin/env python3
"""Independent, fail-closed Ethereum historical Morpho state study for G-A2."""
from __future__ import annotations
import argparse, base64, datetime as dt, fcntl, hashlib, json, os, pathlib, time
import urllib.error, urllib.parse, urllib.request, uuid
from typing import Any

SOURCE = pathlib.Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/gen/ga_morpho_wave/out')
OUT = pathlib.Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/ga2_eth_wave/out')
BUDGET = pathlib.Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/ga-key2-budget/journal.jsonl')
LIMIT_CU, MAX_HTTP, RATE = 800000, 2000, 1.0
CHAIN_ID, MORPHO = 1, '0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb'
UNIV3_FACTORY = '0x1F98431c8aD98523631AE4a59f267346ea31F984'
UNIV3_QUOTER = '0xb27308f9F90D607463bb33eA1BeBb41C27CE5AB6'
V3_GET_POOL_SELECTOR, V3_QUOTE_SELECTOR = '0x1698ee82', '0xf7729d43'
START, END = 1787616000, 1787702400
TARGET = 'PT-reUSD-10DEC2026'
MARKETS = {'0x6acd18854e43f93f5a90446004c35c72a68af1ad99f08cb247782ce6457914ca',
           '0x1e9d614631a7df0ec07fb05b2c8cb2491575fd1a63a33bf187a6afb295a4fc64'}
COST = {'eth_call':26,'eth_getLogs':75,'eth_getBlockByNumber':16,'eth_chainId':1000,'eth_getCode':1000,'eth_getTransactionReceipt':1000}
TOPICS = {'liquidate':'0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41',
          'borrow':'0x570954540bed6b1304a87dfe815a5eda4a648f7097a16240dcd85c9b5fd42a43',
          'repay':'0x52acb05cebbd3cd39715469f22afbf5a17496295ef3bc9bb5944056c63ccaa09'}
WAD, PRICE_SCALE = 10**18, 10**36

def sha256(path: pathlib.Path) -> str:
    h=hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda:f.read(1<<20),b''): h.update(b)
    return h.hexdigest()
def words(v: int|str) -> str:
    n=int(v,16) if isinstance(v,str) and v.startswith('0x') else int(v)
    return f'{n:064x}'
def v3_get_pool_calldata(token_in:str,token_out:str,fee:int)->str:
    return V3_GET_POOL_SELECTOR+words(token_in)+words(token_out)+words(fee)
def v3_quote_calldata(token_in:str,token_out:str,fee:int,amount:int)->str:
    return V3_QUOTE_SELECTOR+words(token_in)+words(token_out)+words(fee)+words(amount)+words(0)
def decode(v: str|None) -> list[int]:
    if not v or v=='0x': return []
    s=v[2:]
    return [int(s[i:i+64],16) for i in range(0,len(s),64)] if len(s)%64==0 else []
def canonical_key(e:dict) -> tuple:
    return (int(e['block']),int(e['tx_index']),int(e['event_id']),e['txhash'].lower(),e['market_id'].lower(),e['borrower'].lower())
def canonical_logs(logs:list[dict])->list[dict]:
    def n(v): return int(v,16) if isinstance(v,str) and v.startswith('0x') else int(v)
    return sorted(logs,key=lambda x:(n(x['blockNumber']),n(x['transactionIndex']),n(x['logIndex']),str(x.get('transactionHash','')).lower()))
def verify_binding(reservation:dict, request:dict, response:dict, body:bytes) -> None:
    rid=reservation.get('request_id')
    if not rid or rid!=request.get('id') or rid!=response.get('id'): raise ValueError('request/response id mismatch')
    if request.get('method')!=reservation.get('method') or request.get('params')!=reservation.get('params'): raise ValueError('reservation method/params mismatch')
    if hashlib.sha256(body).hexdigest()!=reservation.get('response_body_sha256'): raise ValueError('response body SHA mismatch')
    if json.loads(body)!=response: raise ValueError('response object/body mismatch')
def verify_record_binding(reservation:dict, record:dict)->bool:
    """Verify immutable reservation against its persisted request and response bytes."""
    if reservation.get('run')!=record.get('run_id') or reservation.get('request_id')!=record.get('request_id'): raise ValueError('run/request id mismatch')
    request_bytes=record.get('request_body','').encode()
    if not request_bytes or hashlib.sha256(request_bytes).hexdigest()!=reservation.get('request_body_sha256') or hashlib.sha256(request_bytes).hexdigest()!=record.get('request_body_sha256'): raise ValueError('request raw SHA mismatch')
    request=json.loads(request_bytes)
    if request.get('id')!=reservation.get('request_id') or request.get('method')!=reservation.get('method') or request.get('params')!=reservation.get('params'): raise ValueError('request method/params mismatch')
    if record.get('method')!=request.get('method') or record.get('params')!=request.get('params') or record.get('reservation_id')!=request.get('id'): raise ValueError('ledger method/params/reservation mismatch')
    if not record.get('response_body_b64'): return False
    body=base64.b64decode(record['response_body_b64'])
    if hashlib.sha256(body).hexdigest()!=record.get('response_body_sha256'): raise ValueError('response raw SHA mismatch')
    response=json.loads(body)
    if response.get('id')!=request.get('id') or response.get('id')!=record.get('response_id'): raise ValueError('response id mismatch')
    return True
    if response.get('result') is None and response.get('error') is None: raise ValueError('response missing result/error')
def load_events(source: pathlib.Path=SOURCE) -> tuple[list[dict],dict]:
    m=json.loads((source/'manifest.json').read_text()); exp={x['path']:x['sha256'] for x in m['files']}
    if sha256(source/'events_rawall.jsonl')!=exp.get('events_rawall.jsonl'): raise ValueError('events SHA mismatch')
    rows=[json.loads(x) for x in (source/'events_rawall.jsonl').read_text().splitlines()]
    pages={}
    for name,digest in exp.items():
        if name.startswith('raw_') and name.endswith('.json'):
            if sha256(source/name)!=digest: raise ValueError('raw page SHA mismatch: '+name)
            pages[name]=json.loads((source/name).read_text())
    ev=[x for x in rows if int(x.get('chain_id',-1))==1 and START<=int(x['timestamp'])<END and x.get('collateral_symbol')==TARGET and x.get('market_id','').lower() in MARKETS]
    ev.sort(key=canonical_key)
    if len(ev)!=33: raise ValueError(f'exact target census mismatch: {len(ev)}')
    for e in ev: verify_pointer(e,pages,exp,source)
    return ev,{'manifest_sha256':sha256(source/'manifest.json'),'events_sha256':sha256(source/'events_rawall.jsonl'),'expected':exp,'raw_pages':pages}
def verify_pointer(e:dict,pages:dict,expected:dict,source:pathlib.Path=SOURCE)->dict:
    fn=e['source_raw_file']
    if sha256(source/fn)!=expected.get(fn) or e.get('source_raw_sha256')!=expected.get(fn): raise ValueError('raw pointer page SHA mismatch')
    items=pages[fn]['data']['marketTransactions']['items']
    matches=[(i,x) for i,x in enumerate(items) if x.get('txHash','').lower()==e['txhash'].lower() and int(x.get('logIndex',-1))==int(e['event_id'])]
    if len(matches)!=1: raise ValueError('raw event pointer cardinality mismatch')
    i,x=matches[0]
    checks=(int(x['blockNumber'])==int(e['block']) and int(x['txIndex'])==int(e['tx_index']) and int(x['timestamp'])==int(e['timestamp']) and x['market']['marketId'].lower()==e['market_id'].lower() and x['user']['address'].lower()==e['borrower'].lower())
    if not checks: raise ValueError('raw pointer fields mismatch')
    return {'file':fn,'sha256':expected[fn],'item_index':i,'txhash':e['txhash'],'block':int(e['block']),'tx_index':int(e['tx_index']),'log_index':int(e['event_id']),'market_id':e['market_id'],'borrower':e['borrower']}
def mul_div_up(a:int,b:int,d:int)->int:
    if min(a,b)<0 or d<=0: raise ValueError('invalid unsigned math')
    return (a*b+d-1)//d
def taylor(rate:int,elapsed:int)->int:
    first=rate*elapsed; second=first*first//(2*WAD); third=second*first//(3*WAD)
    return first+second+third
def calculate(position:list[int],market:list[int],params:list[int],price:int,rate:int,timestamp:int)->dict:
    if len(position)!=3 or len(market)!=6 or len(params)!=5 or timestamp<market[4]: raise ValueError('invalid state tuple')
    growth=taylor(rate,timestamp-market[4]); total=market[2]+market[2]*growth//WAD
    debt=mul_div_up(position[1],total+1,market[3]+10**6) if position[1] else 0
    max_borrow=(position[2]*price//PRICE_SCALE)*params[4]//WAD
    hf=(max_borrow*WAD//debt) if debt else 2**256-1
    return {'borrow_assets_raw':str(debt),'max_borrow_raw':str(max_borrow),'hf_wad':str(hf),'borrow_shares_raw':str(position[1]),'collateral_raw':str(position[2]),'interest_assets_raw':str(total-market[2])}
def rpc_url()->tuple[str,str]:
    raw=os.environ.get('STATE_RPC_URL','')
    if not raw: raise RuntimeError('STATE_RPC_URL_MISSING')
    secret=raw.rstrip('/').rsplit('/',1)[-1]
    provider=os.environ.get('GA_RPC_PROVIDER','alchemy').lower()
    if provider=='alchemy': return 'https://eth-mainnet.g.alchemy.com/v2/'+secret,secret
    if provider=='custom':
        u=os.environ.get('GA_RPC_ENDPOINT','')
        if not u.startswith(('https://','http://')): raise RuntimeError('CUSTOM_RPC_ENDPOINT_MISSING')
        return u,secret
    raise RuntimeError('RPC_PROVIDER_NOT_ALLOWED')
def public_url(url:str)->str:
    p=urllib.parse.urlsplit(url); return p.scheme+'://'+p.netloc+('/v2/***' if p.path.startswith('/v2/') else '/***')
def clean(v:Any,secret:str)->Any:
    if isinstance(v,str): return v.replace(secret,'[REDACTED]')
    if isinstance(v,list): return [clean(x,secret) for x in v]
    if isinstance(v,dict): return {k:clean(x,secret) for k,x in v.items()}
    return v
def guard_response_body(body:bytes,secret:str)->tuple[bytes,bool]:
    if secret and secret.encode() in body: return b'',True
    return body,False
def reserved_cu(rows:list[dict])->int:
    return sum(int(x.get('cu_reserved',0)) for x in rows)
class Client:
    def __init__(self,url:str,secret:str,out:pathlib.Path,run_id:str='ga2-eth-wave',budget_path:pathlib.Path=BUDGET):
        self.url,self.secret,self.out,self.run_id,self.budget=url,secret,out,run_id,budget_path; self.n=0; self.last=0
        self.ledger=out/'rpc_ledger.jsonl'; self.out.mkdir(parents=True,exist_ok=True)
    def call(self,method:str,params:list)->tuple[Any,dict]:
        if method not in COST: raise RuntimeError('METHOD_NOT_ALLOWLISTED')
        if method=='eth_getLogs':
            p=params[0]
            if int(p['toBlock'],16)-int(p['fromBlock'],16)+1>10: raise RuntimeError('LOG_RANGE_EXCEEDS_10_BLOCKS')
        if self.n>=MAX_HTTP: raise RuntimeError('HTTP_BUDGET_EXHAUSTED')
        rid=f'{self.run_id}-{self.n+1:04d}'; reqobj={'jsonrpc':'2.0','id':rid,'method':method,'params':params}; payload=json.dumps(reqobj,separators=(',',':')).encode()
        if not self.budget.exists(): raise RuntimeError('SHARED_BUDGET_MISSING')
        with self.budget.open('a+') as jf:
            fcntl.flock(jf.fileno(),fcntl.LOCK_EX); jf.seek(0); old=[json.loads(s) for s in jf if s.strip()]
            reserved=reserved_cu(old)
            if reserved+COST[method]>LIMIT_CU: raise RuntimeError('KEY2_CU_BUDGET_EXHAUSTED')
            stamps=[x.get('dispatch_utc') or x.get('utc') for x in old if x.get('dispatch_utc') or x.get('utc')]
            if stamps:
                try:
                    age=(dt.datetime.now(dt.timezone.utc)-dt.datetime.fromisoformat(stamps[-1].replace('Z','+00:00'))).total_seconds()
                    if age<RATE: time.sleep(RATE-age)
                except (ValueError,TypeError): pass
            reservation={'utc':dt.datetime.now(dt.timezone.utc).isoformat(),'dispatch_utc':dt.datetime.now(dt.timezone.utc).isoformat(),'run':self.run_id,'request_id':rid,'method':method,'params':params,'request_body_sha256':hashlib.sha256(payload).hexdigest(),'cu_reserved':COST[method],'cumulative_cu_reserved':reserved+COST[method]}
            jf.seek(0,os.SEEK_END); jf.write(json.dumps(reservation)+'\n'); jf.flush(); os.fsync(jf.fileno()); fcntl.flock(jf.fileno(),fcntl.LOCK_UN)
        self.n+=1; req=urllib.request.Request(self.url,data=payload,headers={'content-type':'application/json'},method='POST'); status=None; body=b''; obj={}; err=None
        self.last=time.monotonic()
        try:
            with urllib.request.urlopen(req,timeout=20) as r: status=r.status; body=r.read()
            obj=json.loads(body)
        except urllib.error.HTTPError as e:
            status=e.code; body=e.read(); err='HTTP_ERROR'
        except Exception as e:
            err=type(e).__name__
        body,redacted=guard_response_body(body,self.secret)
        if redacted: err='SECRET_BODY_UNVERIFIABLE'
        parsed=obj if body else {}
        rec={'run_id':self.run_id,'request_id':rid,'response_id':parsed.get('id'),'method':method,'params':params,'http_status':status,'request_body':payload.decode(),'request_body_sha256':hashlib.sha256(payload).hexdigest(),'response_body_sha256':hashlib.sha256(body).hexdigest(),'response_body_b64':base64.b64encode(body).decode(),'response_body':body.decode(errors='replace') if body else None,'error':err or parsed.get('error'),'endpoint':public_url(self.url),'reservation_id':rid,'response_redacted_unverifiable':err=='SECRET_BODY_UNVERIFIABLE'}
        with self.ledger.open('a') as f: f.write(json.dumps(clean(rec,self.secret))+'\n'); f.flush(); os.fsync(f.fileno())
        textbody=body.decode(errors='replace').lower()
        if status==429 or 'rate limit' in textbody or 'too many requests' in textbody: raise RuntimeError('RATE_LIMIT_STOP')
        if err=='SECRET_BODY_UNVERIFIABLE': raise RuntimeError('SECRET_BODY_UNVERIFIABLE')
        if parsed.get('id')!=rid: raise RuntimeError('RESPONSE_ID_MISMATCH')
        if parsed.get('error'): return None,rec
        return parsed.get('result'),rec

def smoke(client:Client,events:list[dict])->dict:
    chain,cr=client.call('eth_chainId',[]); code,co=client.call('eth_getCode',[MORPHO,'latest'])
    if chain!='0x1' or not code or code=='0x': return {'status':'BLOCKED_HISTORY','reason':'chain/code identity failed','chain_id':chain,'code_bytes':(len(code)-2)//2 if code else 0}
    checks=[]
    for e in [events[0],events[len(events)//2],events[-1]]:
        mid,b=e['market_id'],int(e['block']); call=lambda data,tag:client.call('eth_call',[{'to':MORPHO,'data':data},tag])
        posdata='0x93c52062'+mid[2:]+words(e['borrower'])
        vals=[]
        for label,data,nw in [('market','0x5c60e39a'+mid[2:],6),('position',posdata,3),('params','0x2c3c9157'+mid[2:],5)]:
            old,r=call(data,hex(b)); latest,lr=call(data,'latest'); ow,lw=decode(old),decode(latest)
            vals.append({'label':label,'old':old,'latest':latest,'old_request_id':r['request_id'],'latest_request_id':lr['request_id'],'ok':len(ow)==nw and len(lw)==nw})
        block,br=client.call('eth_getBlockByNumber',[hex(b),False]); rec,rr=client.call('eth_getTransactionReceipt',[e['txhash']])
        logs=rec.get('logs',[]) if isinstance(rec,dict) else []
        match=any(str(x.get('address','')).lower()==MORPHO.lower() and x.get('topics',[]) and x['topics'][0].lower()==TOPICS['liquidate'] and x['topics'][1].lower()==mid.lower() and x['topics'][3].lower()=='0x'+words(e['borrower'])[-64:] and int(x['logIndex'],16)==int(e['event_id']) for x in logs if len(x.get('topics',[]))>=4)
        ok=(all(x['ok'] for x in vals) and isinstance(block,dict) and int(block['timestamp'],16)==int(e['timestamp']) and int(block['number'],16)==b and rec and rec.get('blockHash')==block.get('hash') and int(rec.get('blockNumber','0x0'),16)==b and str(rec.get('transactionHash','')).lower()==e['txhash'].lower() and int(rec.get('transactionIndex','0x0'),16)==int(e['tx_index']) and match)
        checks.append({'event':e['dedup_key'],'block_number':b,'block_hash':block.get('hash') if isinstance(block,dict) else None,'timestamp':int(block['timestamp'],16) if isinstance(block,dict) else None,'receipt_request_id':rr['request_id'],'receipt_event_match':match,'calls':vals,'verified':ok})
    return {'status':'VERIFIED' if all(x['verified'] for x in checks) else 'BLOCKED_HISTORY','identity':{'chain_id':chain,'code_bytes':(len(code)-2)//2,'chain_request_id':cr['request_id'],'code_request_id':co['request_id']},'samples':checks}
def run(out:pathlib.Path=OUT,source:pathlib.Path=SOURCE,full:bool=True)->dict:
    events,src=load_events(source); pages=src['raw_pages']
    records=[{'event':e,'source_pointer':verify_pointer(e,pages,src['expected'],source),'deltas':{str(d):{'status':'UNKNOWN','reason':'NOT_YET_READ'} for d in (1,2,3)}} for e in events]
    out.mkdir(parents=True,exist_ok=True); (out/'state_33x3.json').write_text(json.dumps({'records':records},indent=2))
    url,secret=rpc_url(); c=Client(url,secret,out,run_id='ga2-eth-wave-'+uuid.uuid4().hex[:12])
    gate=smoke(c,events); (out/'smoke.json').write_text(json.dumps(clean(gate,secret),indent=2))
    if gate['status']!='VERIFIED' or not full:
        for r in records:
            r['deltas']={str(d):{'status':'UNKNOWN','reason':'smoke gate failed or smoke-only run'} for d in (1,2,3)}
    else:
        for ri,r in enumerate(records):
            e=r['event']; mid=e['market_id']; borrower=e['borrower']; block=int(e['block'])
            selectors=[('market','0x5c60e39a'+mid[2:],6),('position','0x93c52062'+mid[2:]+words(borrower),3),('params','0x2c3c9157'+mid[2:],5)]
            for delta in (1,2,3):
                bn=block+delta; tag=hex(bn); state={}; bindings=[]
                for label,data,nw in selectors:
                    val,meta=c.call('eth_call',[{'to':MORPHO,'data':data},tag]); state[label]=decode(val); bindings.append(meta['request_id'])
                    if len(state[label])!=nw: state[label]=None
                if state['market'] and state['position'] and state['params']:
                    price,pr=c.call('eth_call',[{'to':'0x'+words(state['params'][2])[-40:],'data':'0xa035b1fe'},tag]); rate,ir=c.call('eth_call',[{'to':'0x'+words(state['params'][3])[-40:],'data':'0x8c00bf6b'+''.join(words(x) for x in state['params'][:5]+state['market'])},tag]); blockobj,br=c.call('eth_getBlockByNumber',[tag,False]); pw,rw=decode(price),decode(rate)
                    params_match=('0x'+words(state['params'][0])[-40:]).lower()==e['loan_asset'].lower() and ('0x'+words(state['params'][1])[-40:]).lower()==e['collateral_asset'].lower()
                    block_match=isinstance(blockobj,dict) and int(blockobj.get('number','0x0'),16)==bn and bool(blockobj.get('hash'))
                    if len(pw)==1 and len(rw)==1 and block_match and params_match:
                        calc=calculate(state['position'],state['market'],state['params'],pw[0],rw[0],int(blockobj['timestamp'],16)); status='VERIFIED'
                    else: calc={k:'UNKNOWN' for k in ('borrow_assets_raw','max_borrow_raw','hf_wad','borrow_shares_raw','collateral_raw')}; status='UNKNOWN'
                    calc.update({'status':status,'block_number':bn,'block_hash':blockobj.get('hash') if isinstance(blockobj,dict) else None,'timestamp':int(blockobj['timestamp'],16) if isinstance(blockobj,dict) else None,'market':state['market'],'position':state['position'],'params':state['params'],'oracle_price':pw[0] if len(pw)==1 else 'UNKNOWN','irm_rate_wad':str(rw[0]) if len(rw)==1 else 'UNKNOWN','request_ids':bindings+[pr['request_id'],ir['request_id'],br['request_id']],'same_block_pre_event_shares':'UNKNOWN','reachable_upper_bound':'UNKNOWN','quote':'UNKNOWN','net':'UNKNOWN'})
                else: calc={'status':'UNKNOWN','reason':'malformed historical Morpho tuples','request_ids':bindings}
                r['deltas'][str(delta)]=calc
            if (ri+1)%5==0: print(f'progress {ri+1}/33 events')
            (out/'state_33x3.json').write_text(json.dumps(clean({'records':records},secret),indent=2))
    out.mkdir(parents=True,exist_ok=True); (out/'state_33x3.json').write_text(json.dumps(clean({'records':records},secret),indent=2))
    ledger=[json.loads(x) for x in (out/'rpc_ledger.jsonl').read_text().splitlines()]
    with BUDGET.open() as f: fcntl.flock(f.fileno(),fcntl.LOCK_SH); budget=[json.loads(x) for x in f if x.strip()]
    reservations={x['request_id']:x for x in budget if x.get('request_id')}
    for x in ledger:
        x['cu_reserved']=reservations.get(x['request_id'],{}).get('cu_reserved','UNMATCHED')
        x['reservation_params_match']=reservations.get(x['request_id'],{}).get('params')==x.get('params')
        try: x['binding_verified']=verify_record_binding(reservations[x['request_id']],x)
        except (KeyError,ValueError,TypeError): x['binding_verified']=False
    counts={s:sum(1 for r in records for d in r['deltas'].values() if d.get('status')==s) for s in ('VERIFIED','UNKNOWN')}
    targets=[d for r in records for d in r['deltas'].values()]
    def is_num(x): return str(x.get('borrow_assets_raw','')).isdigit() and str(x.get('hf_wad','')).isdigit()
    categories={'zero_debt':sum(1 for x in targets if is_num(x) and int(x['borrow_assets_raw'])==0),
                'healthy':sum(1 for x in targets if is_num(x) and int(x['borrow_assets_raw'])>0 and int(x['hf_wad'])>=WAD),
                'unhealthy':sum(1 for x in targets if is_num(x) and int(x['borrow_assets_raw'])>0 and int(x['hf_wad'])<WAD),
                'unknown':sum(1 for x in targets if not is_num(x))}
    verified_request_ids={x['request_id'] for x in ledger if x.get('binding_verified')}
    ga2_reservations=[x for x in budget if str(x.get('run','')).startswith('ga2-eth-')]
    summary={'status':gate['status'],'event_count':len(records),'target_count':sum(len(r['deltas']) for r in records),'state_counts':counts,'classifications':categories,'http_in_output':len(ledger),'cu_this_run':sum(int(x['cu_reserved']) for x in ledger if str(x['cu_reserved']).isdigit()),'cu_shared_reserved':sum(int(x['cu_reserved']) for x in budget),'binding_verified':len(verified_request_ids),'binding_unverified':len(ledger)-len(verified_request_ids),'unmatched_precharges':sum(x.get('request_id') not in verified_request_ids for x in ga2_reservations),'out':str(out)}
    (out/'rpc_ledger.jsonl').write_text(''.join(json.dumps(x)+'\n' for x in ledger))
    (out/'summary.json').write_text(json.dumps(summary,indent=2)); (out/'source_manifest.json').write_text(json.dumps({'tool_sha256':sha256(pathlib.Path(__file__)),'input':{'manifest_sha256':src['manifest_sha256'],'events_sha256':src['events_sha256'],'raw_page_sha256':src['expected']},'state_sha256':sha256(out/'state_33x3.json'),'smoke_sha256':sha256(out/'smoke.json'),'rpc_ledger_sha256':sha256(out/'rpc_ledger.jsonl'),'summary_sha256':sha256(out/'summary.json')},indent=2)); print(json.dumps(summary,indent=2)); return summary

def repair_oracle_irm(out:pathlib.Path=OUT,source:pathlib.Path=SOURCE)->dict:
    events,src=load_events(source)
    if json.loads((out/'smoke.json').read_text()).get('status')!='VERIFIED': raise RuntimeError('REPAIR_REQUIRES_VERIFIED_SMOKE')
    records=json.loads((out/'state_33x3.json').read_text())['records']; bykey={e['dedup_key']:e for e in events}
    if len(records)!=33: raise RuntimeError('REPAIR_EVENT_CENSUS_MISMATCH')
    url,secret=rpc_url(); c=Client(url,secret,out,run_id='ga2-eth-repair-'+uuid.uuid4().hex[:12])
    for ri,row in enumerate(records):
        e=bykey.get(row['event']['dedup_key'])
        if not e or canonical_key(e)!=canonical_key(row['event']): raise RuntimeError('REPAIR_EVENT_IDENTITY_MISMATCH')
        for delta in (1,2,3):
            d=row['deltas'][str(delta)]; market=d.get('market'); pos=d.get('position'); params=d.get('params'); tag=hex(int(e['block'])+delta)
            if not (isinstance(market,list) and len(market)==6 and isinstance(pos,list) and len(pos)==3 and isinstance(params,list) and len(params)==5):
                d.update({'status':'UNKNOWN','reason':'retained state tuple missing'}); continue
            if ('0x'+words(params[0])[-40:]).lower()!=e['loan_asset'].lower() or ('0x'+words(params[1])[-40:]).lower()!=e['collateral_asset'].lower():
                d.update({'status':'UNKNOWN','reason':'historical params mismatch frozen assets'}); continue
            price,pr=c.call('eth_call',[{'to':'0x'+words(params[2])[-40:],'data':'0xa035b1fe'},tag])
            rate,ir=c.call('eth_call',[{'to':'0x'+words(params[3])[-40:],'data':'0x8c00bf6b'+''.join(words(x) for x in params+market)},tag])
            pw,rw=decode(price),decode(rate); ts=d.get('timestamp'); bh=d.get('block_hash')
            if len(pw)==1 and len(rw)==1 and isinstance(ts,int) and bh:
                d.update(calculate(pos,market,params,pw[0],rw[0],ts)); d.update({'status':'VERIFIED','oracle_price':pw[0],'irm_rate_wad':str(rw[0]),'oracle_request_id':pr['request_id'],'irm_request_id':ir['request_id'],'same_block_pre_event_shares':'UNKNOWN','reachable_upper_bound':'UNKNOWN','quote':'UNKNOWN','net':'UNKNOWN'})
            else: d.update({'status':'UNKNOWN','reason':'historical oracle or IRM response invalid','oracle_request_id':pr['request_id'],'irm_request_id':ir['request_id']})
        (out/'state_33x3.json').write_text(json.dumps(clean({'records':records},secret),indent=2))
        if (ri+1)%5==0: print(f'repair progress {ri+1}/33')
    ledger=[json.loads(x) for x in (out/'rpc_ledger.jsonl').read_text().splitlines()]
    with BUDGET.open() as f: fcntl.flock(f.fileno(),fcntl.LOCK_SH); budget=[json.loads(x) for x in f if x.strip()]
    reservations={x['request_id']:x for x in budget if x.get('request_id')}
    for x in ledger:
        x['cu_reserved']=reservations.get(x['request_id'],{}).get('cu_reserved','UNMATCHED')
        x['reservation_params_match']=reservations.get(x['request_id'],{}).get('params')==x.get('params')
        try: x['binding_verified']=verify_record_binding(reservations[x['request_id']],x)
        except (KeyError,ValueError,TypeError): x['binding_verified']=False
    (out/'rpc_ledger.jsonl').write_text(''.join(json.dumps(x)+'\n' for x in ledger))
    targets=[d for r in records for d in r['deltas'].values()]
    numeric=lambda x: str(x.get('borrow_assets_raw','')).isdigit() and str(x.get('hf_wad','')).isdigit()
    verified_request_ids={x['request_id'] for x in ledger if x.get('binding_verified')}; ga2_reservations=[x for x in budget if str(x.get('run','')).startswith('ga2-eth-')]
    summary={'status':'VERIFIED','event_count':33,'target_count':99,'state_counts':{'VERIFIED':sum(x.get('status')=='VERIFIED' for x in targets),'UNKNOWN':sum(x.get('status')!='VERIFIED' for x in targets)},'classifications':{'zero_debt':sum(numeric(x) and int(x['borrow_assets_raw'])==0 for x in targets),'healthy':sum(numeric(x) and int(x['borrow_assets_raw'])>0 and int(x['hf_wad'])>=WAD for x in targets),'unhealthy':sum(numeric(x) and int(x['borrow_assets_raw'])>0 and int(x['hf_wad'])<WAD for x in targets),'unknown':sum(not numeric(x) for x in targets)},'http_in_output':len(ledger),'cu_this_run':sum(int(x['cu_reserved']) for x in ledger if str(x['cu_reserved']).isdigit()),'cu_shared_reserved':sum(int(x['cu_reserved']) for x in budget),'binding_verified':len(verified_request_ids),'binding_unverified':len(ledger)-len(verified_request_ids),'unmatched_precharges':sum(x.get('request_id') not in verified_request_ids for x in ga2_reservations),'out':str(out)}
    (out/'summary.json').write_text(json.dumps(summary,indent=2)); (out/'source_manifest.json').write_text(json.dumps({'tool_sha256':sha256(pathlib.Path(__file__)),'input':{'manifest_sha256':src['manifest_sha256'],'events_sha256':src['events_sha256'],'raw_page_sha256':src['expected']},'state_sha256':sha256(out/'state_33x3.json'),'smoke_sha256':sha256(out/'smoke.json'),'rpc_ledger_sha256':sha256(out/'rpc_ledger.jsonl'),'summary_sha256':sha256(out/'summary.json')},indent=2)); print(json.dumps(summary,indent=2)); return summary

def audit_saved_output(out:pathlib.Path=OUT,source:pathlib.Path=SOURCE)->dict:
    events,src=load_events(source); records=json.loads((out/'state_33x3.json').read_text())['records']
    ledger=[json.loads(x) for x in (out/'rpc_ledger.jsonl').read_text().splitlines()]
    with BUDGET.open() as f: fcntl.flock(f.fileno(),fcntl.LOCK_SH); budget=[json.loads(x) for x in f if x.strip()]
    reservations={x['request_id']:x for x in budget if x.get('request_id')}; good=set()
    for x in ledger:
        reservation=reservations.get(x['request_id']); x['cu_reserved']=reservation.get('cu_reserved','UNMATCHED') if reservation else 'UNMATCHED'
        x['reservation_params_match']=bool(reservation and reservation.get('params')==x.get('params'))
        try: x['binding_verified']=verify_record_binding(reservation,x); good.add(x['request_id'])
        except (KeyError,ValueError,TypeError): x['binding_verified']=False
    by_id={x.get('request_id'):x for x in ledger}; event_by_key={x['dedup_key']:x for x in events}; semantic_good=0
    for row in records:
        event=event_by_key.get(row.get('event',{}).get('dedup_key')); row_good=bool(event and canonical_key(event)==canonical_key(row['event']))
        for delta,d in row.get('deltas',{}).items():
            try:
                bn=int(event['block'])+int(delta); tag=hex(bn); mid=event['market_id']; borrower=event['borrower']; ids=d['request_ids']
                if len(ids)!=6: raise ValueError('request count')
                state_calls=[('0x5c60e39a'+mid[2:],d['market']),('0x93c52062'+mid[2:]+words(borrower),d['position']),('0x2c3c9157'+mid[2:],d['params'])]
                for rid,(data,expected) in zip(ids[:3],state_calls):
                    rec=by_id[rid]; req=json.loads(rec['request_body'])
                    if not rec.get('binding_verified') or req['method']!='eth_call' or req['params']!=[{'to':MORPHO,'data':data},tag] or decode(json.loads(base64.b64decode(rec['response_body_b64']))['result'])!=expected: raise ValueError('state call mismatch')
                blockrec=by_id[ids[5]]; breq=json.loads(blockrec['request_body']); blockobj=json.loads(base64.b64decode(blockrec['response_body_b64']))['result']
                if breq['method']!='eth_getBlockByNumber' or breq['params']!=[tag,False] or int(blockobj['number'],16)!=bn or blockobj['hash']!=d['block_hash'] or int(blockobj['timestamp'],16)!=d['timestamp']: raise ValueError('block anchor mismatch')
                for rid,address,calldata,expected in ((d['oracle_request_id'],'0x'+words(d['params'][2])[-40:],'0xa035b1fe',d['oracle_price']),
                                                       (d['irm_request_id'],'0x'+words(d['params'][3])[-40:],'0x8c00bf6b'+''.join(words(x) for x in d['params']+d['market']),int(d['irm_rate_wad']))):
                    rec=by_id[rid]; req=json.loads(rec['request_body']); response=json.loads(base64.b64decode(rec['response_body_b64']))
                    if not rec.get('binding_verified') or req['method']!='eth_call' or req['params']!=[{'to':address,'data':calldata},tag] or decode(response['result'])!=[expected]: raise ValueError('oracle/IRM binding mismatch')
                if ('0x'+words(d['params'][0])[-40:]).lower()!=event['loan_asset'].lower() or ('0x'+words(d['params'][1])[-40:]).lower()!=event['collateral_asset'].lower(): raise ValueError('frozen asset mismatch')
                calc=calculate(d['position'],d['market'],d['params'],int(d['oracle_price']),int(d['irm_rate_wad']),d['timestamp'])
                for key in ('borrow_assets_raw','max_borrow_raw','hf_wad','borrow_shares_raw','collateral_raw','interest_assets_raw'):
                    if str(d.get(key))!=str(calc[key]): raise ValueError('integer recalculation mismatch')
                d['semantic_evidence_verified']=True
            except (KeyError,ValueError,TypeError,IndexError):
                d['semantic_evidence_verified']=False; d['status']='UNKNOWN'; d['reason']='raw method/params/response/block binding or integer recheck failed'
            row_good=row_good and d.get('semantic_evidence_verified') is True
        if row_good: semantic_good+=sum(1 for d in row['deltas'].values() if d.get('semantic_evidence_verified'))
    (out/'rpc_ledger.jsonl').write_text(''.join(json.dumps(x)+'\n' for x in ledger))
    (out/'state_33x3.json').write_text(json.dumps({'records':records},indent=2))
    targets=[d for r in records for d in r['deltas'].values()]; numeric=lambda x:x.get('semantic_evidence_verified') is True and str(x.get('borrow_assets_raw','')).isdigit() and str(x.get('hf_wad','')).isdigit()
    ga2r=[x for x in budget if str(x.get('run','')).startswith('ga2-eth-')]
    quote_path=out/'quote_attempts.json'; quote_summary=None
    if quote_path.exists():
        q=json.loads(quote_path.read_text()); quote_summary={'unhealthy_states':q.get('target_states',0),'direct_pools_found':q.get('direct_pools_found',0),'verified_direct_quotes':q.get('verified_quotes',0),'net':'UNKNOWN'}
    summary={'status':json.loads((out/'smoke.json').read_text()).get('status'),'event_count':len(records),'target_count':len(targets),'state_evidence_verified':semantic_good,'state_counts':{'VERIFIED':sum(x.get('semantic_evidence_verified') is True for x in targets),'UNKNOWN':sum(x.get('semantic_evidence_verified') is not True for x in targets)},'classifications':{'zero_debt':sum(numeric(x) and int(x['borrow_assets_raw'])==0 for x in targets),'healthy':sum(numeric(x) and int(x['borrow_assets_raw'])>0 and int(x['hf_wad'])>=WAD for x in targets),'unhealthy':sum(numeric(x) and int(x['borrow_assets_raw'])>0 and int(x['hf_wad'])<WAD for x in targets),'unknown':sum(not numeric(x) for x in targets)},'quote_attempts':quote_summary,'http_in_output':len(ledger),'cu_this_run':sum(int(x['cu_reserved']) for x in ledger if str(x['cu_reserved']).isdigit()),'cu_shared_reserved':sum(int(x['cu_reserved']) for x in budget),'binding_verified':len(good),'binding_unverified':len(ledger)-len(good),'unmatched_precharges':sum(x.get('request_id') not in good for x in ga2r),'known_gaps':['same-block pre-event borrow shares UNKNOWN','non-Uniswap and indirect routes unproven; only direct V3 standard fee tiers checked','no captured shares, liquidation reachability, historical FX, gas, slippage, L1 or flash-fee net evidence','33 events are a census only of the frozen asset/day slice, not a representative all-assets sample','G0153 multi-wave pass remains evidence-pending'],'out':str(out)}
    (out/'summary.json').write_text(json.dumps(summary,indent=2)); mf={'tool_sha256':sha256(pathlib.Path(__file__)),'input':{'manifest_sha256':src['manifest_sha256'],'events_sha256':src['events_sha256'],'raw_page_sha256':src['expected']},'state_sha256':sha256(out/'state_33x3.json'),'smoke_sha256':sha256(out/'smoke.json'),'rpc_ledger_sha256':sha256(out/'rpc_ledger.jsonl'),'summary_sha256':sha256(out/'summary.json')}
    if quote_path.exists(): mf['quote_attempts_sha256']=sha256(quote_path)
    if (out/'stdout.log').exists(): mf['stdout_sha256']=sha256(out/'stdout.log')
    (out/'source_manifest.json').write_text(json.dumps(mf,indent=2)); print(json.dumps(summary,indent=2)); return summary
def probe_direct_v3(out:pathlib.Path=OUT)->dict:
    """Try only exact historical direct V3 pools for targets remaining unhealthy."""
    if json.loads((out/'smoke.json').read_text()).get('status')!='VERIFIED': raise RuntimeError('QUOTE_REQUIRES_VERIFIED_SMOKE')
    records=json.loads((out/'state_33x3.json').read_text())['records']; pairs=[]
    for row in records:
        for delta,d in row['deltas'].items():
            if d.get('status')=='VERIFIED' and int(d.get('borrow_assets_raw','0'))>0 and int(d.get('hf_wad',WAD))<WAD: pairs.append((row,int(delta),d))
    url,secret=rpc_url(); c=Client(url,secret,out,run_id='ga2-eth-v3quote-'+uuid.uuid4().hex[:12]); probes=[]
    anchor=hex(int(pairs[0][2]['block_number'])) if pairs else 'latest'
    fc_code,fc=c.call('eth_getCode',[UNIV3_FACTORY,anchor]); qu_code,qc=c.call('eth_getCode',[UNIV3_QUOTER,anchor])
    deployments={'factory':{'address':UNIV3_FACTORY,'code_bytes':(len(fc_code)-2)//2 if fc_code and fc_code!='0x' else 0,'request_id':fc['request_id']},'quoter':{'address':UNIV3_QUOTER,'code_bytes':(len(qu_code)-2)//2 if qu_code and qu_code!='0x' else 0,'request_id':qc['request_id']}}
    result={}
    if not fc_code or fc_code=='0x' or not qu_code or qu_code=='0x': result={'status':'UNVERIFIED_DEPLOYMENT','deployments':deployments,'probes':[]}
    else:
        for row,delta,d in pairs:
            e=row['event']; token_in=e['collateral_asset']; token_out=e['loan_asset']; tag=hex(int(d['block_number'])); amount=int(d.get('collateral_raw','0')); found=[]
            for fee in (100,500,3000,10000):
                calldata=v3_get_pool_calldata(token_in,token_out,fee)
                pool_raw,meta=c.call('eth_call',[{'to':UNIV3_FACTORY,'data':calldata},tag]); pool='0x'+(pool_raw or '0x')[2:].rjust(64,'0')[-40:]
                item={'event':e['dedup_key'],'delta':delta,'block':int(d['block_number']),'fee':fee,'pool':pool,'factory_request_id':meta['request_id'],'pool_code_bytes':0,'quote_raw':'UNKNOWN','quote_request_id':None,'input_collateral_raw':str(amount)}
                if int(pool,16)!=0 and amount>0:
                    code,cm=c.call('eth_getCode',[pool,tag]); item['pool_code_bytes']=(len(code)-2)//2 if code and code!='0x' else 0; item['pool_code_request_id']=cm['request_id']
                    if item['pool_code_bytes']:
                        qdata=v3_quote_calldata(token_in,token_out,fee,amount)
                        quoted,qm=c.call('eth_call',[{'to':UNIV3_QUOTER,'data':qdata},tag]); qw=decode(quoted); item['quote_request_id']=qm['request_id']
                        if len(qw)==1: item['quote_raw']=str(qw[0]); item['quote_status']='VERIFIED_DIRECT_QUOTER'
                        else: item['quote_status']='UNKNOWN_QUOTER_REVERT_OR_MALFORMED'
                if int(pool,16)!=0: found.append(item)
                probes.append(item)
            d['quote']=({'status':'UNKNOWN','reason':'no direct Uniswap V3 pool found at tested 100/500/3000/10000 fees'} if not found else {'status':'VERIFIED_DIRECT_QUOTER' if any(x.get('quote_status')=='VERIFIED_DIRECT_QUOTER' for x in found) else 'UNKNOWN','scope':'direct Uniswap V3 only; not execution proof','input_collateral_raw':str(amount),'candidate_pools':found})
            d['net']='UNKNOWN'
    if 'probes' not in result: result={'status':'ATTEMPTED','deployments':deployments,'target_states':len(pairs),'direct_pools_found':sum(int(x['pool'],16)!=0 for x in probes),'verified_quotes':sum(x.get('quote_status')=='VERIFIED_DIRECT_QUOTER' for x in probes),'probes':probes,'limitations':['only direct Uniswap V3 fee tiers 100/500/3000/10000 were checked','other venues and routes remain unproven','gas, historical FX, slippage, L1, flash fees and reachability remain UNKNOWN']}
    (out/'state_33x3.json').write_text(json.dumps({'records':records},indent=2)); (out/'quote_attempts.json').write_text(json.dumps(clean(result,secret),indent=2))
    sm=json.loads((out/'summary.json').read_text()); sm['quote_attempts']={'unhealthy_states':len(pairs),'direct_pools_found':result.get('direct_pools_found',0),'verified_direct_quotes':result.get('verified_quotes',0),'net':'UNKNOWN'}; (out/'summary.json').write_text(json.dumps(sm,indent=2))
    mf=json.loads((out/'source_manifest.json').read_text()); mf['state_sha256']=sha256(out/'state_33x3.json'); mf['quote_attempts_sha256']=sha256(out/'quote_attempts.json'); mf['summary_sha256']=sha256(out/'summary.json'); (out/'source_manifest.json').write_text(json.dumps(mf,indent=2))
    print(json.dumps({'status':result['status'],'unhealthy_states':len(pairs),'direct_pools_found':result.get('direct_pools_found',0),'verified_quotes':result.get('verified_quotes',0),'quote_file':str(out/'quote_attempts.json')},indent=2)); return result

def main():
    p=argparse.ArgumentParser(); p.add_argument('--out',type=pathlib.Path,default=OUT); p.add_argument('--source',type=pathlib.Path,default=SOURCE); p.add_argument('--smoke-only',action='store_true'); p.add_argument('--repair-oracle-irm',action='store_true'); p.add_argument('--audit-only',action='store_true'); p.add_argument('--probe-direct-v3',action='store_true'); a=p.parse_args()
    try: probe_direct_v3(a.out) if a.probe_direct_v3 else audit_saved_output(a.out,a.source) if a.audit_only else repair_oracle_irm(a.out,a.source) if a.repair_oracle_irm else run(a.out,a.source,not a.smoke_only)
    except Exception as e:
        safe_codes={'RATE_LIMIT_STOP','SECRET_BODY_UNVERIFIABLE','RESPONSE_ID_MISMATCH','KEY2_CU_BUDGET_EXHAUSTED','HTTP_BUDGET_EXHAUSTED','SHARED_BUDGET_MISSING','RPC_NETWORK_NOT_ALLOWED'}
        code=str(e) if str(e) in safe_codes else type(e).__name__
        a.out.mkdir(parents=True,exist_ok=True); state=a.out/'state_33x3.json'; doc=json.loads(state.read_text()) if state.exists() else {'records':[]}
        for row in doc.get('records',[]):
            for d in row.get('deltas',{}).values():
                if d.get('status')=='NOT_YET_READ': d.update({'status':'UNKNOWN','reason':code})
        if state.exists(): state.write_text(json.dumps(doc,indent=2))
        ledger_path=a.out/'rpc_ledger.jsonl'; ledger=[json.loads(x) for x in ledger_path.read_text().splitlines() if x.strip()] if ledger_path.exists() else []
        try:
            with BUDGET.open() as f: fcntl.flock(f.fileno(),fcntl.LOCK_SH); budget=[json.loads(x) for x in f if x.strip()]
            reserved=sum(int(x.get('cu_reserved',0)) for x in budget)
        except Exception: reserved='UNKNOWN'
        report={'status':'STOPPED','reason_code':code,'state_file_sha256':sha256(state) if state.exists() else None,'http_output_rows':len(ledger),'cu_shared_reserved':reserved,'unknown_delta_targets':sum(1 for row in doc.get('records',[]) for d in row.get('deltas',{}).values() if d.get('status')!='VERIFIED')}
        (a.out/'stop_report.json').write_text(json.dumps(report,indent=2)); print(json.dumps(report,indent=2))
if __name__=='__main__': main()
