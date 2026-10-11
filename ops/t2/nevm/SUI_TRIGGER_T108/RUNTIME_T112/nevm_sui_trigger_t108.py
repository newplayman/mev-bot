# T112: fix NAVI observed canonical event origin and widen exclusive checkpoint edges.
#!/usr/bin/env python3
"""Finite daily public Sui event collector; conclusions are assembled from data."""
import argparse, datetime as dt, hashlib, json, pathlib, time, urllib.request, urllib.error
try:
    from .nevm_sui_trigger_t108_parser import classify, parse_records
except ImportError:
    from nevm_sui_trigger_t108_parser import classify, parse_records

URL='https://graphql.mainnet.sui.io/graphql'; MAX_ATTEMPTS=600; MAX_BYTES=8*1024*1024; MAX_PAGES=50; MIN_INTERVAL=10.0
UTC=dt.timezone.utc

class Budget:
    def __init__(self, path, month_path):
        self.path=path; self.month_path=month_path; self.path.parent.mkdir(parents=True,exist_ok=True)
        self.data=json.loads(self.path.read_text()) if self.path.exists() else {'attempts':0,'aux':0,'pages':0,'last_request_epoch':0}
        self.month=json.loads(self.month_path.read_text()) if self.month_path.exists() else {'data_bytes':0}
    def save(self):
        self.path.write_text(json.dumps(self.data,indent=2)+'\n'); self.month_path.write_text(json.dumps(self.month,indent=2)+'\n')

def stamp(): return dt.datetime.now(UTC).isoformat()
def ledger_entry(query,status,raw,err=None): return {'ledger_utc':stamp(),'url':URL,'query':query,'status':status,'error':err,'bytes':len(raw),'sha256':hashlib.sha256(raw).hexdigest(),'feed':'Sui GraphQL'}

def fetch(query, root, budget, ledger, feed='sui_graphql'):
    body=json.dumps({'query':query}).encode(); retry=0
    while True:
        if budget.data['attempts']>=MAX_ATTEMPTS: raise RuntimeError('daily attempt budget exhausted')
        if budget.month['data_bytes']+MAX_BYTES>(1<<30): raise RuntimeError('monthly 1 GiB data budget reached; stop before request')
        delay=MIN_INTERVAL-(time.time()-budget.data['last_request_epoch'])
        if delay>0: time.sleep(delay)
        budget.data['attempts']+=1; attempt_id=budget.data['attempts']; budget.data['last_request_epoch']=time.time(); budget.save()
        raw=b''; status=None; error=None
        try:
            with urllib.request.urlopen(urllib.request.Request(URL,data=body,headers={'Content-Type':'application/json'}),timeout=30) as r:
                status=r.status; raw=r.read(MAX_BYTES+1)
            if len(raw)>MAX_BYTES: raise ValueError('response exceeds 8 MiB')
            rawdir=root/'raw'; rawdir.mkdir(parents=True,exist_ok=True); rawpath=rawdir/f'{attempt_id:06d}.response.json'
            with rawpath.open('xb') as f: f.write(raw)
            budget.month['data_bytes']+=len(raw); budget.save()
            ledger.append(ledger_entry(query,status,raw)); ledger[-1]['raw_file']=str(rawpath)
            if status==429: raise urllib.error.HTTPError(URL,429,'rate limited',{},None)
            data=json.loads(raw)
            if data.get('errors'): raise RuntimeError('GraphQL errors: '+json.dumps(data['errors'])[:500])
            return data
        except urllib.error.HTTPError as e:
            status=e.code; error=f'HTTP {e.code}'; raw=e.read(MAX_BYTES+1)
            if len(raw)>MAX_BYTES: raise RuntimeError('error response exceeds 8 MiB')
            rawdir=root/'raw'; rawdir.mkdir(parents=True,exist_ok=True); rawpath=rawdir/f'{attempt_id:06d}.response.json'
            with rawpath.open('xb') as f: f.write(raw)
            budget.month['data_bytes']+=len(raw); budget.save()
            ledger.append(ledger_entry(query,status,raw,error)); ledger[-1]['raw_file']=str(rawpath)
            if e.code!=429 or retry>=4: raise
            time.sleep(min(60,2**retry)); retry+=1
        except Exception as e:
            if not ledger or ledger[-1].get('query')!=query: ledger.append(ledger_entry(query,status,raw,type(e).__name__+':'+str(e)))
            raise

def gql(root,budget,ledger,query):
    result=fetch(query,root,budget,ledger)
    if not isinstance(result.get('data'),dict): raise RuntimeError('missing GraphQL data')
    return result['data']

def checkpoint_at(root,budget,ledger,seq):
    d=gql(root,budget,ledger,f'query {{ checkpoint(sequenceNumber:{seq}) {{ sequenceNumber timestamp }} }}')['checkpoint']
    return int(d['sequenceNumber']),dt.datetime.fromisoformat(d['timestamp'].replace('Z','+00:00')).astimezone(UTC)

def find_checkpoint(root,budget,ledger,head,target,anchors=()):
    known=[]
    for x in anchors:
        t=dt.datetime.fromisoformat(x['timestamp_utc'].replace('Z','+00:00')).astimezone(UTC)
        if x['sequence']<=head: known.append((int(x['sequence']),t))
    _,head_ts=checkpoint_at(root,budget,ledger,head); known.append((head,head_ts))
    lower=max((x for x in known if x[1]<=target),default=(0,dt.datetime.fromtimestamp(0,UTC)),key=lambda x:x[1])
    upper=min((x for x in known if x[1]>target),default=(head,head_ts),key=lambda x:x[1])
    lo,hi=lower[0],upper[0]
    while lo<hi:
        if hi-lo<=1: return lo
        lts,uts=lower[1],upper[1]
        span=(uts-lts).total_seconds()
        ratio=(target-lts).total_seconds()/span if span>0 else 0.5
        mid=max(lo+1,min(hi-1,lo+int((hi-lo)*ratio)))
        seq,ts=checkpoint_at(root,budget,ledger,mid)
        if ts<=target: lo=seq; lower=(seq,ts)
        else: hi=seq; upper=(seq,ts)
    return lo

def collect_type(root,budget,ledger,event_type,start_cp,end_cp,window_start,window_end,run_uid,protocol):
    cursor=None; seen_cursors=set(); records=[]; pages=0; threshold_stop=False
    while True:
        if budget.data['pages']>=MAX_PAGES: raise RuntimeError(f'{protocol} shared page cap reached; partial retained')
        after=f', after:{json.dumps(cursor)}' if cursor else ''
        q=f'query {{ events(first:50{after}, filter:{{afterCheckpoint:{start_cp},beforeCheckpoint:{end_cp},type:"{event_type}"}}) {{ nodes {{ sequenceNumber timestamp sender {{ address }} contents {{ type {{ repr }} json }} transaction {{ digest }} }} pageInfo {{ hasNextPage endCursor }} }} }}'
        conn=gql(root,budget,ledger,q)['events']; pages+=1; budget.data['pages']+=1; budget.save()
        rows=conn.get('nodes') or []; info=conn.get('pageInfo') or {}; records.extend(rows)
        if info.get('hasNextPage') is False: break
        # T112: preserve a proven count lower bound instead of discarding it on a page cap.
        counted={(e.get('transaction',{}).get('digest'),e.get('sequenceNumber')) for e in records if e.get('timestamp') and window_start <= dt.datetime.fromisoformat(e['timestamp'].replace('Z','+00:00')) < window_end and e.get('transaction',{}).get('digest') and e.get('sequenceNumber') is not None}
        if len(counted)>200: threshold_stop=True; break
        cursor=info.get('endCursor')
        if not rows or not cursor or cursor in seen_cursors: raise RuntimeError(f'{protocol} pagination cursor failed to advance')
        seen_cursors.add(cursor)
    normalized=[]
    for e in records:
        normalized.append({'timestamp_utc':e.get('timestamp'),'digest':(e.get('transaction') or {}).get('digest'),'event_seq':e.get('sequenceNumber'),'contents':((e.get('contents') or {}).get('json') or {})})
    parsed=parse_records(normalized,window_start.isoformat(),window_end.isoformat(),source_complete=not threshold_stop)
    if threshold_stop: parsed['gaps'].append('count_lower_bound_over_threshold; pagination_stopped')
    # Immutable response captures are named by run, protocol and ledger ordinal.
    rawdir=root/'raw'/run_uid; rawdir.mkdir(parents=True,exist_ok=True)
    return parsed,pages

def day_window(day):
    d=dt.date.fromisoformat(day); start=dt.datetime.combine(d,dt.time(),UTC); return start,start+dt.timedelta(days=1)

def main():
    global MAX_ATTEMPTS
    ap=argparse.ArgumentParser(); ap.add_argument('--config',required=True); ap.add_argument('--out',required=True); ap.add_argument('--date',required=True); ap.add_argument('--max-api',type=int,default=MAX_ATTEMPTS); ap.add_argument('--max-seconds',type=int,default=1800); a=ap.parse_args()
    MAX_ATTEMPTS=min(MAX_ATTEMPTS,a.max_api)
    started=time.monotonic(); cfg=json.loads(pathlib.Path(a.config).read_text()); out=pathlib.Path(a.out); out.mkdir(parents=True,exist_ok=False); budget=Budget(out.parent/f'.budget-{a.date}.json',out.parent/f'.monthly-{a.date[:7]}.json'); ledger=[]; day_start,day_end=day_window(a.date); run_uid=dt.datetime.now(UTC).strftime('%Y%m%dT%H%M%S%fZ')
    result={'run_uid':run_uid,'date_utc':a.date,'window':{'start_inclusive':day_start.isoformat(),'end_exclusive':day_end.isoformat()},'protocols':{},'ledger':ledger}
    try:
        head=int(gql(out,budget,ledger,'query { checkpoint { sequenceNumber timestamp } }')['checkpoint']['sequenceNumber'])
        anchors=cfg.get('checkpoint_anchors',[])
        lo=find_checkpoint(out,budget,ledger,head,day_start,anchors); hi=find_checkpoint(out,budget,ledger,head,day_end,anchors)
        for name,event_types in [('suilend',['0xf95b06141ed4a174f239417323bde3f209b972f5930d8521ea38a52aff3a6ddf::lending_market::LiquidateEvent']),('navi',['0x1e4a13a0494d5facdbe8473e74127b838c2d446ecec0ce262e2eddafa77259cb::event::LiquidationEvent'])]:
            merged=[]; page_count=0; gaps=[]
            for typ in event_types:
                if time.monotonic()-started>a.max_seconds: raise RuntimeError('run timeout budget exhausted')
                parsed,pages=collect_type(out,budget,ledger,typ,max(0,lo-1),hi+1,day_start,day_end,run_uid,name); merged.extend(parsed['records']); page_count+=pages; gaps.extend(parsed['gaps'])
            # dedup across NAVI event types and surface unknown timestamp/identity as incomplete coverage.
            parsed=parse_records(merged,day_start.isoformat(),day_end.isoformat(),source_complete=True); parsed['gaps'].extend(gaps); parsed['coverage_complete']=not parsed['gaps']
            bonus=None; bonus_reason='NAVI event has no explicit reward field' if name=='navi' else 'Suilend conversion needs per-event verified coinMetadata decimals and current USD price'
            if name=='suilend' and parsed['coverage_complete']:
                bonus_reason='Suilend event bonus fields captured, but price/metadata adapter unavailable; USD remains UNKNOWN'
            row={'event_count':parsed['event_count'],'unique_tx':parsed['unique_tx'],'estimated_executor_bonus_usd':bonus,'coverage':'COMPLETE' if parsed['coverage_complete'] else 'PARTIAL','pages':page_count,'event_types':event_types,'gaps':parsed['gaps'],'bonus_reason':bonus_reason}
            row['classification']=classify(row['event_count'],bonus,row['coverage']=='COMPLETE'); result['protocols'][name]=row
        result['checkpoint_parameters']={'head_sequence':head,'start_checkpoint':lo,'end_checkpoint_exclusive':hi,'read_utc':stamp()}
    except Exception as e:
        result['error']=type(e).__name__+': '+str(e); result['partial']=True
        for name in ('suilend','navi'): result['protocols'].setdefault(name,{'event_count':None,'unique_tx':None,'estimated_executor_bonus_usd':None,'coverage':'UNKNOWN','classification':classify(None,None,False),'gap':result['error']})
    classifications=[r['classification'] for r in result['protocols'].values()]
    result['overall']='TRIGGER' if any(x.startswith('TRIGGER') for x in classifications) else ('BLOCKED' if any(x=='BLOCKED' for x in classifications) else ('PRICE_BLOCKED' if any(x=='PRICE_BLOCKED' for x in classifications) else 'NO_TRIGGER'))
    (out/'RESULT.json').write_text(json.dumps(result,indent=2)+'\n'); (out/'ledger.jsonl').write_text(''.join(json.dumps({k:v for k,v in x.items() if k!='_saved'})+'\n' for x in ledger)); budget.save()
    return 0 if not result.get('partial') else 2
if __name__=='__main__': raise SystemExit(main())
