#!/usr/bin/env python3
"""Independent, fail-closed Ethereum historical Morpho state study for G-A3."""
from __future__ import annotations
import argparse, base64, datetime as dt, fcntl, hashlib, json, os, pathlib, time
import sys
import urllib.error, urllib.parse, urllib.request, uuid
from typing import Any

SOURCE = pathlib.Path('/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/gen/ga_morpho_wave/out')
OUT = pathlib.Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/ga3_eth_wave/out')
BUDGET = pathlib.Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/ga-key2-budget/journal.jsonl')
LIMIT_CU, MAX_HTTP, RATE = 800000, 2000, 1.0
CHAIN_ID, MORPHO = 1, '0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb'
START, END = 1790380800, 1790467200
TARGETS = {'sNUSD', 'AVLT'}
COST = {'eth_call':26,'eth_getLogs':75,'eth_getBlockByNumber':16,'eth_chainId':1000,'eth_getCode':1000,'eth_getTransactionReceipt':1000}
TOPICS = {'liquidate':'0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41'}
WAD, PRICE_SCALE = 10**18, 10**36

def sha256(path: pathlib.Path) -> str:
    h=hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda:f.read(1<<20),b''): h.update(b)
    return h.hexdigest()
def words(v: int|str) -> str:
    n=int(v,16) if isinstance(v,str) and v.startswith('0x') else int(v)
    return f'{n:064x}'
def decode(v: str|None) -> list[int]:
    if not v or v=='0x': return []
    s=v[2:]
    return [int(s[i:i+64],16) for i in range(0,len(s),64)] if len(s)%64==0 else []
def canonical_key(e:dict) -> tuple:
    return (int(e['block']),int(e['tx_index']),int(e['event_id']),e['txhash'].lower(),e['market_id'].lower(),e['borrower'].lower())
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
    if response.get('result') is None and response.get('error') is None: raise ValueError('response missing result/error')
    return True
def load_events(source: pathlib.Path=SOURCE) -> tuple[list[dict],dict]:
    m=json.loads((source/'manifest.json').read_text()); exp={x['path']:x['sha256'] for x in m['files']}
    if sha256(source/'events_rawall.jsonl')!=exp.get('events_rawall.jsonl'): raise ValueError('events SHA mismatch')
    rows=[json.loads(x) for x in (source/'events_rawall.jsonl').read_text().splitlines()]
    pages={}
    for name,digest in exp.items():
        if name.startswith('raw_') and name.endswith('.json'):
            if sha256(source/name)!=digest: raise ValueError('raw page SHA mismatch: '+name)
            pages[name]=json.loads((source/name).read_text())
    ev=[x for x in rows if int(x.get('chain_id',-1))==1 and START<=int(x['timestamp'])<END and x.get('collateral_symbol') in TARGETS]
    ev.sort(key=canonical_key)
    if len(ev)!=36 or sum(x.get('collateral_symbol')=='sNUSD' for x in ev)!=35 or sum(x.get('collateral_symbol')=='AVLT' for x in ev)!=1: raise ValueError(f'exact target census mismatch: {len(ev)}')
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
    def __init__(self,url:str,secret:str,out:pathlib.Path,run_id:str='ga3-eth-wave',budget_path:pathlib.Path=BUDGET):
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

def state_plan(event:dict,delta:int)->tuple[int,list[tuple[str,str,int]]]:
    """Return the exact block and ABI calls for one independently addressable state point."""
    if delta not in (1,2,3): raise ValueError('DELTA_NOT_ALLOWED')
    mid=event['market_id']; borrower=event['borrower']
    return int(event['block'])+delta,[('market','0x5c60e39a'+mid[2:],6),
        ('position','0x93c52062'+mid[2:]+words(borrower),3),('params','0x2c3c9157'+mid[2:],5)]

def parent_review_cases(records:list[dict])->list[dict]:
    """Expose one raw-amount, request-bound example for each sampled collateral asset."""
    cases=[]
    for symbol in ('sNUSD','AVLT'):
        row=next(r for r in records if r['event']['collateral_symbol']==symbol)
        event=row['event']; deltas={}
        for delta,state in row['deltas'].items():
            deltas[delta]={k:state.get(k) for k in ('status','block_number','block_hash','timestamp','borrow_assets_raw','max_borrow_raw','hf_wad','request_ids','oracle_request_id','irm_request_id','semantic_evidence_verified')}
        cases.append({'asset_bucket':symbol,'event_binding':{'block':int(event['block']),'tx_index':int(event['tx_index']),'log_index':int(event['event_id']),'tx_hash':event['txhash'],'market':event['market_id'],'borrower':event['borrower'],'source_raw_file':row['source_pointer']['file'],'source_raw_sha256':row['source_pointer']['sha256']},'deltas':deltas})
    return cases

def collect_matrix(events:list[dict],records:list[dict],client:Client,out:pathlib.Path)->None:
    """Read and durably persist the full 36x3 matrix; malformed responses remain UNKNOWN."""
    for ri,(e,row) in enumerate(zip(events,records)):
        for delta in (1,2,3):
            bn,selectors=state_plan(e,delta); tag=hex(bn); state={}; bindings=[]
            for label,data,nw in selectors:
                val,meta=client.call('eth_call',[{'to':MORPHO,'data':data},tag]); decoded=decode(val)
                state[label]=decoded if len(decoded)==nw else None; bindings.append(meta['request_id'])
            if all(state[k] is not None for k in ('market','position','params')):
                market,position,params=state['market'],state['position'],state['params']
                price,pr=client.call('eth_call',[{'to':'0x'+words(params[2])[-40:],'data':'0xa035b1fe'},tag])
                irdata='0x8c00bf6b'+''.join(words(x) for x in params[:5]+market)
                rate,ir=client.call('eth_call',[{'to':'0x'+words(params[3])[-40:],'data':irdata},tag])
                blockobj,br=client.call('eth_getBlockByNumber',[tag,False]); pw,rw=decode(price),decode(rate)
                params_match=('0x'+words(params[0])[-40:]).lower()==e['loan_asset'].lower() and ('0x'+words(params[1])[-40:]).lower()==e['collateral_asset'].lower()
                block_match=isinstance(blockobj,dict) and int(blockobj.get('number','0x0'),16)==bn and bool(blockobj.get('hash')) and isinstance(blockobj.get('timestamp'),str)
                if len(pw)==1 and len(rw)==1 and block_match and params_match:
                    ts=int(blockobj['timestamp'],16); calc=calculate(position,market,params,pw[0],rw[0],ts); status='VERIFIED'
                else:
                    ts=int(blockobj['timestamp'],16) if block_match else None
                    calc={k:'UNKNOWN' for k in ('borrow_assets_raw','max_borrow_raw','hf_wad','borrow_shares_raw','collateral_raw','interest_assets_raw')}; status='UNKNOWN'
                calc.update({'status':status,'block_number':bn,'block_hash':blockobj.get('hash') if isinstance(blockobj,dict) else None,'timestamp':ts,'market':market,'position':position,'params':params,'oracle_price':pw[0] if len(pw)==1 else 'UNKNOWN','irm_rate_wad':str(rw[0]) if len(rw)==1 else 'UNKNOWN','oracle_request_id':pr['request_id'],'irm_request_id':ir['request_id'],'request_ids':bindings+[pr['request_id'],ir['request_id'],br['request_id']],'same_block_pre_event_shares':'UNKNOWN','reachable_upper_bound':'UNKNOWN','quote':{'status':'UNKNOWN','reason':'no evidenced executable amount/route'},'net':'UNKNOWN'})
            else: calc={'status':'UNKNOWN','reason':'malformed historical Morpho tuples','request_ids':bindings}
            calc['asset_bucket']=e['collateral_symbol']
            row['deltas'][str(delta)]=calc
        if (ri+1)%3==0: print(f'progress {ri+1}/36 events')
        (out/'state_36x3.json').write_text(json.dumps({'records':records},indent=2))

def run(out:pathlib.Path=OUT,source:pathlib.Path=SOURCE,full:bool=True)->dict:
    events,src=load_events(source); pages=src['raw_pages']
    records=[{'event':e,'source_pointer':verify_pointer(e,pages,src['expected'],source),'deltas':{str(d):{'status':'UNKNOWN','reason':'NOT_YET_READ'} for d in (1,2,3)}} for e in events]
    out.mkdir(parents=True,exist_ok=True); (out/'state_36x3.json').write_text(json.dumps({'records':records},indent=2))
    url,secret=rpc_url(); c=Client(url,secret,out,run_id='ga3-eth-wave-'+uuid.uuid4().hex[:12])
    gate=smoke(c,events); (out/'smoke.json').write_text(json.dumps(clean(gate,secret),indent=2))
    if gate['status']!='VERIFIED' or not full:
        for r in records:
            r['deltas']={str(d):{'status':'UNKNOWN','reason':'smoke gate failed or smoke-only run'} for d in (1,2,3)}
    else:
        collect_matrix(events,records,c,out)
    out.mkdir(parents=True,exist_ok=True); (out/'state_36x3.json').write_text(json.dumps(clean({'records':records},secret),indent=2))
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
    own_reservations=[x for x in budget if str(x.get('run','')).startswith('ga3-eth-')]
    shared_cu=sum(int(x.get('cu_reserved',0)) for x in budget)
    asset_counts={}
    for symbol in ('sNUSD','AVLT'):
        subset=[d for r in records if r['event']['collateral_symbol']==symbol for d in r['deltas'].values()]
        asset_counts[symbol]={'events':sum(r['event']['collateral_symbol']==symbol for r in records),'states':len(subset),
            'verified':sum(d.get('status')=='VERIFIED' for d in subset),'unknown':sum(d.get('status')!='VERIFIED' for d in subset)}
    ledger_ids={x.get('request_id') for x in ledger}
    summary={'status':gate['status'],'event_count':len(records),'asset_event_counts':{'sNUSD':35,'AVLT':1},'asset_counts':asset_counts,'target_count':sum(len(r['deltas']) for r in records),'state_counts':counts,'classifications':categories,'http_in_output':len(ledger),'cu_this_run':sum(int(x['cu_reserved']) for x in ledger if str(x['cu_reserved']).isdigit()),'cu_shared_reserved':shared_cu,'cu_shared_remaining':LIMIT_CU-shared_cu,'binding_verified':len(verified_request_ids),'binding_unverified':len(ledger)-len(verified_request_ids),'orphan_precharges':sum(x.get('request_id') not in ledger_ids for x in own_reservations),'out':str(out)}
    (out/'rpc_ledger.jsonl').write_text(''.join(json.dumps(x)+'\n' for x in ledger))
    (out/'summary.json').write_text(json.dumps(summary,indent=2)); config={'chain_id':CHAIN_ID,'morpho':MORPHO,'start_utc':START,'end_utc':END,'targets':sorted(TARGETS),'cost':COST,'http_limit':MAX_HTTP,'cu_limit':LIMIT_CU,'rate_per_second':RATE}
    mf={'tool_sha256':sha256(pathlib.Path(__file__)),'config_sha256':hashlib.sha256(json.dumps(config,sort_keys=True).encode()).hexdigest(),'input':{'manifest_sha256':src['manifest_sha256'],'events_sha256':src['events_sha256'],'raw_page_sha256':src['expected']},'state_sha256':sha256(out/'state_36x3.json'),'smoke_sha256':sha256(out/'smoke.json'),'rpc_ledger_sha256':sha256(out/'rpc_ledger.jsonl'),'summary_sha256':sha256(out/'summary.json')}
    (out/'source_manifest.json').write_text(json.dumps(mf,indent=2)); print(json.dumps(summary,indent=2)); return summary

def audit_saved_output(out:pathlib.Path=OUT,source:pathlib.Path=SOURCE)->dict:
    events,src=load_events(source); records=json.loads((out/'state_36x3.json').read_text())['records']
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
                d['status']='VERIFIED'
                d.pop('reason',None)
            except (KeyError,ValueError,TypeError,IndexError):
                d['semantic_evidence_verified']=False; d['status']='UNKNOWN'; d['reason']='raw method/params/response/block binding or integer recheck failed'
            row_good=row_good and d.get('semantic_evidence_verified') is True
        if row_good: semantic_good+=sum(1 for d in row['deltas'].values() if d.get('semantic_evidence_verified'))
    (out/'rpc_ledger.jsonl').write_text(''.join(json.dumps(x)+'\n' for x in ledger))
    (out/'state_36x3.json').write_text(json.dumps({'records':records},indent=2))
    targets=[d for r in records for d in r['deltas'].values()]; numeric=lambda x:x.get('semantic_evidence_verified') is True and str(x.get('borrow_assets_raw','')).isdigit() and str(x.get('hf_wad','')).isdigit()
    own_reservations=[x for x in budget if str(x.get('run','')).startswith('ga3-eth-')]; shared_cu=sum(int(x.get('cu_reserved',0)) for x in budget)
    asset_counts={}
    for symbol in ('sNUSD','AVLT'):
        subset=[d for r in records if r['event']['collateral_symbol']==symbol for d in r['deltas'].values()]
        asset_counts[symbol]={'events':sum(r['event']['collateral_symbol']==symbol for r in records),'states':len(subset),
            'verified':sum(d.get('semantic_evidence_verified') is True for d in subset),
            'zero_debt':sum(numeric(d) and int(d['borrow_assets_raw'])==0 for d in subset),
            'healthy':sum(numeric(d) and int(d['borrow_assets_raw'])>0 and int(d['hf_wad'])>=WAD for d in subset),
            'unhealthy':sum(numeric(d) and int(d['borrow_assets_raw'])>0 and int(d['hf_wad'])<WAD for d in subset),
            'unknown':sum(not numeric(d) for d in subset)}
    summary={'status':json.loads((out/'smoke.json').read_text()).get('status'),'event_count':len(records),'asset_event_counts':{'sNUSD':35,'AVLT':1},'asset_counts':asset_counts,'target_count':len(targets),'state_evidence_verified':semantic_good,'state_counts':{'VERIFIED':sum(x.get('semantic_evidence_verified') is True for x in targets),'UNKNOWN':sum(x.get('semantic_evidence_verified') is not True for x in targets)},'classifications':{'zero_debt':sum(numeric(x) and int(x['borrow_assets_raw'])==0 for x in targets),'healthy':sum(numeric(x) and int(x['borrow_assets_raw'])>0 and int(x['hf_wad'])>=WAD for x in targets),'unhealthy':sum(numeric(x) and int(x['borrow_assets_raw'])>0 and int(x['hf_wad'])<WAD for x in targets),'unknown':sum(not numeric(x) for x in targets)},'parent_review_cases':parent_review_cases(records),'http_in_output':len(ledger),'cu_this_run':sum(int(x['cu_reserved']) for x in ledger if str(x['cu_reserved']).isdigit()),'cu_shared_reserved':shared_cu,'cu_shared_remaining':LIMIT_CU-shared_cu,'binding_verified':len(good),'binding_unverified':len(ledger)-len(good),'orphan_precharges':sum(x.get('request_id') not in {r.get('request_id') for r in ledger} for x in own_reservations),'known_gaps':['same-block pre-event borrow shares UNKNOWN','route and executable liquidation amount remain UNKNOWN; no route quote attempted','no captured shares, liquidation reachability, historical FX, gas, slippage, L1 or flash-fee net evidence','36 events are a census only of the frozen asset/day slice, not a representative all-assets sample','G015 three-band target remains evidence-pending; state-only wave is not economics'],'out':str(out)}
    (out/'summary.json').write_text(json.dumps(summary,indent=2)); config={'chain_id':CHAIN_ID,'morpho':MORPHO,'start_utc':START,'end_utc':END,'targets':sorted(TARGETS),'cost':COST,'http_limit':MAX_HTTP,'cu_limit':LIMIT_CU,'rate_per_second':RATE}
    mf={'tool_sha256':sha256(pathlib.Path(__file__)),'config_sha256':hashlib.sha256(json.dumps(config,sort_keys=True).encode()).hexdigest(),'input':{'manifest_sha256':src['manifest_sha256'],'events_sha256':src['events_sha256'],'raw_page_sha256':src['expected']},'state_sha256':sha256(out/'state_36x3.json'),'smoke_sha256':sha256(out/'smoke.json'),'rpc_ledger_sha256':sha256(out/'rpc_ledger.jsonl'),'summary_sha256':sha256(out/'summary.json')}
    (out/'source_manifest.json').write_text(json.dumps(mf,indent=2)); print(json.dumps(summary,indent=2)); return summary
def main():
    p=argparse.ArgumentParser(); p.add_argument('--out',type=pathlib.Path,default=OUT); p.add_argument('--source',type=pathlib.Path,default=SOURCE); p.add_argument('--smoke-only',action='store_true'); p.add_argument('--audit-only',action='store_true'); a=p.parse_args()
    try:
        audit_saved_output(a.out,a.source) if a.audit_only else run(a.out,a.source,not a.smoke_only)
        sys.stdout.flush()
        mfpath=a.out/'source_manifest.json'; stdout_path=a.out/'stdout.log'
        if mfpath.exists() and stdout_path.exists():
            mf=json.loads(mfpath.read_text()); mf['stdout_sha256']=sha256(stdout_path); mfpath.write_text(json.dumps(mf,indent=2))
    except Exception as e:
        safe_codes={'RATE_LIMIT_STOP','SECRET_BODY_UNVERIFIABLE','RESPONSE_ID_MISMATCH','KEY2_CU_BUDGET_EXHAUSTED','HTTP_BUDGET_EXHAUSTED','SHARED_BUDGET_MISSING','RPC_NETWORK_NOT_ALLOWED'}
        code=str(e) if str(e) in safe_codes else type(e).__name__
        a.out.mkdir(parents=True,exist_ok=True); state=a.out/'state_36x3.json'; doc=json.loads(state.read_text()) if state.exists() else {'records':[]}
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
