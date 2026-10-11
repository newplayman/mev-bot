#!/usr/bin/env python3
"""Read-only, append-only Robinhood stock-token observation scheduler."""
from __future__ import annotations
import argparse, datetime as dt, fcntl, hashlib, json, os, pathlib, subprocess, time, urllib.error, urllib.request

URL = 'https://api.robinhood.com/rhj/assets'
CUTOFF = '2026-10-25T00:00:00Z'
CHAIN = 4663
ROOT = pathlib.Path('/Volumes/My Passport/Local-Migrations/codex-t2/lc-b-20261011').resolve()
LEASE = pathlib.Path('/Volumes/My Passport/Local-Migrations/codex-t2/r046/family-node-shared.lock')
MAX_REQUESTS = 50


def confined(path):
    p = pathlib.Path(path).expanduser().resolve()
    if p != ROOT and ROOT not in p.parents:
        raise ValueError(f'path outside allowed root: {p}')
    return p


def identity(asset):
    deps = asset.get('deployments') if isinstance(asset, dict) else None
    matches = [d for d in deps or [] if isinstance(d, dict) and d.get('chainId') == CHAIN]
    if len(matches) != 1: return None
    addr = matches[0].get('contractAddress')
    if not isinstance(addr, str) or len(addr) != 42 or not addr.startswith('0x'): return None
    try: int(addr[2:], 16)
    except ValueError: return None
    return f'{CHAIN}:{addr.lower()}'


def clean_metadata(a): return {k:v for k,v in a.items() if k != 'deployments'}


def normalize(rows):
    cur={}; unknown=[]; ambiguous=set()
    for a in rows:
        i=identity(a)
        if i is None or i in ambiguous: unknown.append(a); continue
        if i in cur: cur.pop(i); ambiguous.add(i); unknown.append(a); continue
        cur[i]=a
    return cur,unknown


def diff_assets(previous, rows):
    cur,unknown=normalize(rows)
    if previous is None: return {'baseline':True,'added':[],'removed':[],'changed':[],'unknown':unknown,'current':cur}
    old=previous
    added=sorted(cur.keys()-old.keys()); removed=sorted(old.keys()-cur.keys())
    changed=[i for i in sorted(cur.keys()&old.keys()) if clean_metadata(cur[i]) != clean_metadata(old[i]) or cur[i].get('deployments') != old[i].get('deployments')]
    return {'baseline':False,'added':added,'removed':removed,'changed':changed,'unknown':unknown,'current':cur}


def append_jsonl(path, row):
    p=confined(path); p.parent.mkdir(parents=True,exist_ok=True)
    with p.open('a',encoding='utf8') as f:
        f.write(json.dumps(row,sort_keys=True,separators=(',',':'))+'\n'); f.flush(); os.fsync(f.fileno())


def load_state(path,journal_path=None):
    p=confined(path)
    state=json.loads(p.read_text()) if p.exists() else {'baseline':None,'assets':{},'events':[],'notified':[],'last_utc':None}
    if journal_path is None or not confined(journal_path).exists(): return state
    # Journal is authoritative after a crash between append and checkpoint.
    assets={}; events=[]; notified=[]; baseline=None; latest={}; last_utc=None; last_fetch_utc=None
    with confined(journal_path).open(encoding='utf8') as f:
        for line in f:
            try: row=json.loads(line)
            except Exception: continue
            typ=row.get('type'); ident=row.get('identity')
            if typ=='baseline' and baseline is None:
                baseline={'sha256':row.get('sha256'),'observed_utc':row.get('utc')}; assets.update(row.get('assets',{})); last_utc=row.get('utc')
            elif typ in ('added','changed') and ident and isinstance(row.get('asset'),dict): assets[ident]=row['asset']; last_utc=row.get('utc')
            elif typ=='removed' and ident: assets.pop(ident,None); last_utc=row.get('utc')
            elif typ=='window_start': events.append({k:row[k] for k in ('identity','first_observed_utc','window_end_utc','status') if k in row})
            elif typ=='notification_attempt' and ident and ident not in notified: notified.append(ident)
            elif typ=='pool_observation' and ident: latest[ident]=row
            elif typ=='fetch_attempt': last_fetch_utc=row.get('utc')
    if baseline is not None:
        state.update(baseline=baseline,assets=assets,events=events,notified=notified,pool_latest=list(latest.values()),last_utc=last_utc,last_fetch_utc=last_fetch_utc)
    return state


def atomic_checkpoint(path,state):
    p=confined(path); p.parent.mkdir(parents=True,exist_ok=True)
    tmp=confined(p.parent/(p.name+'.tmp'))
    with tmp.open('w',encoding='utf8') as f:
        f.write(json.dumps(state,sort_keys=True)+'\n'); f.flush(); os.fsync(f.fileno())
    os.replace(tmp,p)


def seed_raw(raw_path,state_path,journal_path):
    """Seed an offline baseline only from a hash-bound, successful raw snapshot."""
    raw=confined(raw_path); sp=confined(state_path); jp=confined(journal_path)
    if not raw.is_file(): raise ValueError(f'raw snapshot missing: {raw}')
    sidecar=confined(raw.parent/'snapshot.json')
    if not sidecar.is_file(): raise ValueError('snapshot.json missing beside raw snapshot')
    meta=json.loads(sidecar.read_text(encoding='utf8'))
    body=raw.read_bytes(); digest=hashlib.sha256(body).hexdigest()
    if meta.get('url')!=URL: raise ValueError('snapshot URL mismatch')
    if meta.get('http_status')!=200: raise ValueError('snapshot HTTP status is not 200')
    if meta.get('sha256')!=digest: raise ValueError('snapshot raw SHA256 mismatch')
    if pathlib.Path(meta.get('raw_path','')).resolve()!=raw: raise ValueError('snapshot raw path mismatch')
    payload=json.loads(body)
    rows=payload if isinstance(payload,list) else payload.get('assets') if isinstance(payload,dict) else None
    if not isinstance(rows,list): raise ValueError('raw snapshot must be a list or contain an assets list')
    observed=dt.datetime.fromtimestamp(raw.stat().st_mtime,dt.timezone.utc).isoformat().replace('+00:00','Z')
    state=load_state(sp,jp)
    existing=state.get('baseline')
    if existing:
        if existing.get('sha256')==digest: return 'SEEDED_IDEMPOTENT'
        raise ValueError('refusing to overwrite existing baseline')
    cur,_=normalize(rows)
    state.update(baseline={'sha256':digest,'observed_utc':observed,'interval_upper_bound_utc':observed,'raw_path':str(raw)},assets=cur,events=[],notified=[],last_utc=observed,last_snapshot_sha256=digest)
    append_jsonl(jp,{'type':'baseline','utc':observed,'sha256':digest,'raw_path':str(raw),'raw_mtime_utc':observed,'interval_upper_bound_utc':observed,'assets':cur})
    atomic_checkpoint(sp,state)
    return 'SEEDED'


def t2_notify_callback(identity_value,digest):
    msg=f'LC asset added identity={identity_value} snapshot_raw_sha256={digest}'
    subprocess.run(['/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-t2tools/bin/t2-notify',msg],check=True,timeout=15)


def dry_notify_callback(identity_value,digest):
    return {'identity':identity_value,'snapshot_raw_sha256':digest,'dry_run':True}


def dry_stop_notify(reason):
    return {'reason':reason,'dry_run':True}


def apply_snapshot(state,rows,digest,observed,journal_path=None):
    cur,unknown=normalize(rows)
    if state.get('baseline') is None:
        delta={'baseline':True,'added':[],'removed':[],'changed':[],'unknown':unknown,'current':cur}
        state['baseline']={'sha256':digest,'observed_utc':observed}
        state['assets']=cur
        if journal_path: append_jsonl(journal_path,{'type':'baseline','utc':observed,'sha256':digest,'assets':cur})
    else:
        old=state.get('assets',{})
        delta=diff_assets(old,rows)
        for kind,key in [('added','added'),('changed','changed'),('removed','removed')]:
            for ident in delta[key]:
                row={'type':kind,'identity':ident,'utc':observed,'snapshot_sha256':digest}
                if kind!='removed': row['asset']=cur[ident]
                if journal_path: append_jsonl(journal_path,row)
                if kind=='added' and ident not in {e['identity'] for e in state['events']}:
                    end=(dt.datetime.fromisoformat(observed.replace('Z','+00:00'))+dt.timedelta(hours=72)).isoformat().replace('+00:00','Z')
                    event={'identity':ident,'first_observed_utc':observed,'window_end_utc':end,'status':'ACTIVE'}
                    state.setdefault('events',[]).append(event)
                    if journal_path: append_jsonl(journal_path,{'type':'window_start',**event})
        state['assets']=cur
    state.setdefault('assets',cur); state.setdefault('events',[]); state.setdefault('notified',[])
    state['last_utc']=observed; state['last_snapshot_sha256']=digest
    return delta


def http_once(run_dir, opener=None):
    d=confined(run_dir); d.mkdir(parents=True,exist_ok=True)
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*args): raise urllib.error.HTTPError(args[0].full_url,args[2],'redirect forbidden',args[3],args[4])
    opener=opener or urllib.request.build_opener(NoRedirect())
    req=urllib.request.Request(URL,method='GET',headers={'User-Agent':'lc-assets-monitor/2.0'})
    try:
        with opener.open(req,timeout=20) as r: status,body=r.status,r.read(16*1024*1024+1)
    except urllib.error.HTTPError as e: status,body=e.code,e.read(16*1024*1024+1)
    digest=hashlib.sha256(body).hexdigest()
    (d/'assets.raw.json').write_bytes(body)
    (d/'snapshot.json').write_text(json.dumps({'url':URL,'http_status':status,'sha256':digest,'raw_path':str(d/'assets.raw.json')},sort_keys=True)+'\n')
    if status==429: raise RuntimeError('HTTP_429_STOP')
    if status!=200: raise RuntimeError(f'HTTP_{status}_STOP')
    if len(body)>16*1024*1024: raise RuntimeError('RESPONSE_SIZE_LIMIT_STOP')
    try: payload=json.loads(body)
    except Exception as e: raise RuntimeError('INVALID_JSON_STOP') from e
    rows=payload if isinstance(payload,list) else payload.get('assets') if isinstance(payload,dict) else None
    if not isinstance(rows,list): raise RuntimeError('INVALID_ASSET_SHAPE_STOP')
    return status,digest,rows


def price_evidence(asset,route,slot0,*,protocol_verified=False,hook_verified=False):
    if not isinstance(route,dict) or not slot0 or not protocol_verified or hook_verified is not True:
        return {'price':'UNKNOWN','unit':'UNKNOWN','reason':'pool protocol, hook, or route evidence incomplete'}
    try:
        from tools.lb_weekend_observer import validate_route_binding,pool_quote_per_token,decode_slot0_layout
        checks=route.get('checks',{})
        required=('code_nonempty','token0_match','token1_match','fee_match','liquidity_positive','slot0_decoded','chain_4663','factory_identity')
        if not all(checks.get(k) is True for k in required):
            return {'price':'UNKNOWN','unit':'UNKNOWN','reason':'route binding missing factory, chain, token, fee, code, decimals, liquidity, or slot0 evidence'}
        if route.get('hook_address','').lower() not in ('','0x'+'0'*40) and route.get('hook_documented') is not True:
            return {'price':'UNKNOWN','unit':'UNKNOWN','reason':'V4 hook is not known and documented'}
        if not validate_route_binding(route,asset):
            return {'price':'UNKNOWN','unit':'UNKNOWN','reason':'LB route binding failed'}
        decode_slot0_layout(slot0)
        quote=route.get('quote_address')
        value=pool_quote_per_token(route,slot0)
        return {'price':value,'unit':f'{quote}/stock_token','quote_address':quote,'reason':'verified raw pool quote per stock token; no fiat conversion'}
    except Exception as e:
        return {'price':'UNKNOWN','unit':'UNKNOWN','reason':f'{type(e).__name__}: {e}'}


def observe_duration(previous,current,max_gap_seconds=600):
    if not previous or not current or previous.get('unit')!=current.get('unit') or current.get('unit') in (None,'UNKNOWN'):
        return {'duration_seconds':0,'status':'UNKNOWN','reason':'missing or inconsistent normalized unit'}
    gap=(dt.datetime.fromisoformat(current['utc'].replace('Z','+00:00'))-dt.datetime.fromisoformat(previous['utc'].replace('Z','+00:00'))).total_seconds()
    if gap<=0 or gap>max_gap_seconds: return {'duration_seconds':0,'status':'RESET_GAP','reason':'adjacent observations gap exceeds 600 seconds'}
    return {'duration_seconds':previous.get('duration_seconds',0)+gap,'status':'CONTIGUOUS','reason':'same-unit adjacent observations'}


def score(duration_seconds,independent_addresses,sample_n,denominator, economic_evidence=None):
    degenerate=sample_n<3 or denominator is None or abs(denominator)<1e-12
    proven=bool(isinstance(economic_evidence,dict) and economic_evidence.get('verdict')=='PROVEN' and len(economic_evidence.get('normalizer_addresses',[]))>=3)
    passed=not degenerate and duration_seconds>3600 and proven and independent_addresses>=3
    verdict='PASS' if passed else ('DEGENERATE' if degenerate else 'UNKNOWN')
    return {'passed':passed,'degenerate':degenerate,'duration_seconds':duration_seconds,'independent_addresses':independent_addresses,'sample_n':sample_n,'denominator':denominator,'verdict':verdict}


def conclusion(criteria):
    if criteria.get('verdict')=='PASS': return f"满足：持续{criteria['duration_seconds']}秒，独立地址{criteria['independent_addresses']}个"
    if criteria.get('verdict')=='DEGENERATE': return f"DEGENERATE：样本{criteria['sample_n']}个，分母={criteria['denominator']}"
    return f"UNKNOWN：持续{criteria.get('duration_seconds',0)}秒，独立地址{criteria.get('independent_addresses',0)}个"


def economic_verdict(tx=None,receipt=None,asset_conservation=None,cost=None):
    valid_tx=isinstance(tx,dict) and all(tx.get(k) is not None for k in ('hash','block_number','block_hash','gross','gross_unit'))
    status=(receipt or {}).get('status') if isinstance(receipt,dict) else None
    try: receipt_ok=(int(status,16)==1 if isinstance(status,str) else status==1)
    except ValueError: receipt_ok=False
    valid_receipt=isinstance(receipt,dict) and valid_tx and receipt.get('transaction_hash')==tx.get('hash') and receipt.get('block_number')==tx.get('block_number') and receipt.get('block_hash')==tx.get('block_hash') and receipt_ok
    valid_conservation=isinstance(asset_conservation,dict) and asset_conservation.get('verified') is True and asset_conservation.get('tx_hash')==(tx or {}).get('hash') and asset_conservation.get('block_number')==(tx or {}).get('block_number') and asset_conservation.get('block_hash')==(tx or {}).get('block_hash')
    actors=(asset_conservation or {}).get('normalizers',[]) if isinstance(asset_conservation,dict) else []
    proven=valid_tx and valid_receipt and valid_conservation
    if not proven: return {'verdict':'UNKNOWN','gross':'UNKNOWN','net':'UNKNOWN','normalizer_addresses':[],'reason':'缺少匹配交易、成功回执或因果资产守恒证据'}
    valid_actors={a['address'].lower() for a in actors if isinstance(a,dict) and isinstance(a.get('address'),str) and len(a['address'])==42 and a['address'].startswith('0x') and all(c in '0123456789abcdefABCDEF' for c in a['address'][2:]) and a.get('tx_hash')==tx['hash'] and a.get('block_number')==tx['block_number'] and a.get('block_hash')==tx['block_hash'] and a.get('receipt_verified') is True and a.get('normalizes_spread') is True and isinstance(a.get('conservation_delta'),(int,float)) and a['conservation_delta']!=0}
    if len(valid_actors)<3: return {'verdict':'UNKNOWN','gross':tx['gross'],'net':'UNKNOWN','normalizer_addresses':sorted(valid_actors),'reason':'少于3个有守恒行动证明的独立 normalizer 地址'}
    gross=tx.get('gross')
    if not isinstance(cost,dict) or cost.get('tx_hash')!=tx.get('hash') or cost.get('unit')!=tx.get('gross_unit') or cost.get('block_number')!=tx.get('block_number') or cost.get('block_hash')!=tx.get('block_hash') or not isinstance(cost.get('amount'),(int,float)) or not isinstance(gross,(int,float)):
        return {'verdict':'UNKNOWN','gross':gross,'net':'UNKNOWN','normalizer_addresses':sorted(valid_actors),'reason':'gross/cost单位不匹配或成本字段不完整'}
    return {'verdict':'PROVEN','gross':gross,'gross_unit':tx['gross_unit'],'cost':cost['amount'],'net':gross-cost['amount'],'net_unit':tx['gross_unit'],'normalizer_addresses':sorted(valid_actors),'reason':'交易、回执、守恒行动与同单位成本完整'}


def notify_once(identity_value,digest,callback): callback(identity_value,digest)


def append_pool_observations(state,utc,observer,journal_path):
    prev_by={x.get('pool_key',x.get('identity')):x for x in state.get('pool_latest',[])}
    outputs=[]
    for event in state.get('events',[]):
        if event['status']!='ACTIVE' or utc>=event['window_end_utc']: continue
        try: row=observer(event['identity'],event) if observer else None
        except Exception as e: row={'status':'UNKNOWN','reason':f'observer error: {type(e).__name__}: {e}'}
        rows=row if isinstance(row,list) else [row]
        for row in rows:
            row=row if isinstance(row,dict) else {'status':'UNKNOWN','reason':'pool observer unavailable'}
            required=('block_number','block_hash','block_time_utc','protocol','factory','hook','decimals0','decimals1','slot0_sha256','price','unit')
            missing=[k for k in required if row.get(k) is None]
            if missing: row.update(status='UNKNOWN',reason=row.get('reason') or 'missing fields: '+','.join(missing))
            if row.get('price')=='UNKNOWN' or row.get('unit') in (None,'UNKNOWN'): row['status']='UNKNOWN'
            row.update(type='pool_observation',identity=event['identity'],utc=row.get('block_time_utc') or utc,first_observed_utc=event['first_observed_utc'])
            row['pool_key']=event['identity']+'|'+str(row.get('pool',row.get('pool_id','unknown')))
            previous=prev_by.get(row['pool_key'])
            if previous:
                prior=dict(previous, duration_seconds=previous.get('duration',{}).get('duration_seconds',0))
                row['duration']=observe_duration(prior,{'utc':row.get('block_time_utc',utc),'unit':row.get('unit'),'duration_seconds':prior['duration_seconds']})
            else: row['duration']={'duration_seconds':0,'status':'FIRST','reason':'first observation'}
            append_jsonl(journal_path,row); outputs.append(row)
    # Cross-pool state is grouped only by identical token identity and quote unit.
    groups={}
    for r in outputs:
        if isinstance(r.get('price'),(int,float)) and r.get('unit') not in (None,'UNKNOWN') and r.get('token0') and r.get('token1'):
            key=(r['identity'],r.get('unit')); groups.setdefault(key,[]).append(r)
    spread_latest=[]
    previous={ (x.get('identity'),x.get('unit')):x for x in state.get('spread_latest',[]) }
    for (ident,unit),rs in groups.items():
        if len(rs)<2: continue
        vals=[float(r['price']) for r in rs]; lo,hi=min(vals),max(vals); delta=hi-lo
        bps=(delta/abs(lo))*10000 if abs(lo)>1e-12 else None
        sample_time=rs[0].get('block_time_utc') or utc
        nowrow={'type':'cross_pool_spread','identity':ident,'unit':unit,'min_price':lo,'max_price':hi,'spread':delta,'spread_bps':bps,'pool_identities':[r.get('pool',r.get('pool_id')) for r in rs],'block_number':min(r['block_number'] for r in rs),'block_hashes':[r['block_hash'] for r in rs],'utc':sample_time,'status':'OBSERVED' if delta>0 else 'ZERO_SPREAD'}
        p=previous.get((ident,unit)); gap=0
        if p:
            gap=(dt.datetime.fromisoformat(sample_time.replace('Z','+00:00'))-dt.datetime.fromisoformat(p['utc'].replace('Z','+00:00'))).total_seconds()
        nowrow['duration_seconds']=(p.get('duration_seconds',0)+gap if p and 0<gap<=600 and delta>0 else 0)
        append_jsonl(journal_path,nowrow); spread_latest.append(nowrow)
    state['pool_latest']=outputs
    state['spread_latest']=spread_latest
    return outputs


def run_scheduler(run_dir,state_path,clock,get_once,pool_observer=None,notify_callback=None,stop_notify=None,max_cycles=None,interval=600,pid_path=None,journal_path=None,sleeper=time.sleep):
    rd=confined(run_dir); sp=confined(state_path); jp=confined(journal_path or (rd/'events.jsonl')); pp=confined(pid_path or (rd/'scheduler.pid'))
    rd.mkdir(parents=True,exist_ok=True); sp.parent.mkdir(parents=True,exist_ok=True)
    lock=confined(rd/'scheduler.lock')
    with lock.open('a+') as lf:
        try: fcntl.flock(lf,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: return 'LOCKED'
        if pp.exists() and pp.read_text().strip():
            try: pid=int(pp.read_text().strip())
            except Exception: return 'PID_GUARD_INVALID'
            try: os.kill(pid,0); return 'PID_GUARD_ACTIVE'
            except ProcessLookupError: pass
            except PermissionError: return 'PID_GUARD_ACTIVE'
        state=load_state(sp,jp)
        if not state.get('baseline') or not state['baseline'].get('sha256'):
            return 'UNSEEDED_REFUSE'
        baseline_sha=state['baseline']['sha256']
        try:
            with jp.open(encoding='utf8') as journal:
                baseline_rows=[json.loads(line) for line in journal if line.strip()]
        except (FileNotFoundError,ValueError): baseline_rows=[]
        if not any(r.get('type')=='baseline' and r.get('sha256')==baseline_sha for r in baseline_rows): return 'BASELINE_JOURNAL_MISMATCH'
        pp.write_text(str(os.getpid())+'\n')
        append_jsonl(jp,{'type':'scheduler_start','utc':clock(),'pid':os.getpid()})
        cycles=0
        try:
            while True:
                now=clock()
                if now>=CUTOFF: return 'CUTOFF'
                state=load_state(sp,jp); previous_fetch=state.get('last_fetch_utc')
                if previous_fetch:
                    prior=dt.datetime.fromisoformat(previous_fetch.replace('Z','+00:00'))
                    current=dt.datetime.fromisoformat(now.replace('Z','+00:00'))
                    remaining=max(0.0,interval-(current-prior).total_seconds())
                    cutoff_left=(dt.datetime.fromisoformat(CUTOFF.replace('Z','+00:00'))-current).total_seconds()
                    if remaining>0:
                        if remaining>=cutoff_left: return 'CUTOFF'
                        sleeper(remaining); now=clock()
                        current=dt.datetime.fromisoformat(now.replace('Z','+00:00'))
                        if (current-prior).total_seconds()<interval: return 'CADENCE_WAIT'
                append_jsonl(jp,{'type':'fetch_attempt','utc':now})
                try: _,digest,rows=get_once(rd)
                except RuntimeError as e:
                    if str(e)=='HTTP_429_STOP':
                        if stop_notify is None:
                            append_jsonl(jp,{'type':'notification_failed','utc':now,'reason':'429 stop notifier unavailable','status':'FAILED'})
                            return 'STOP_NOTIFY_UNAVAILABLE'
                        try: stop_notify(str(e))
                        except Exception as ne:
                            append_jsonl(jp,{'type':'notification_failed','utc':now,'reason':f'{type(ne).__name__}: {ne}','status':'FAILED'})
                            return 'STOP_NOTIFY_FAILED'
                        append_jsonl(jp,{'type':'stop_notification','utc':now,'reason':'HTTP_429_STOP'})
                    return str(e)
                state=load_state(sp,jp); delta=apply_snapshot(state,rows,digest,now,jp)
                pending=[]
                for ident in delta['added']:
                    if ident not in state['notified']:
                        state['notified'].append(ident)
                        append_jsonl(jp,{'type':'notification_attempt','identity':ident,'utc':now,'snapshot_sha256':digest})
                        pending.append(ident)
                if pool_observer and hasattr(pool_observer,'begin_cycle'): pool_observer.begin_cycle()
                try: append_pool_observations(state,now,pool_observer,jp)
                finally:
                    if pool_observer and hasattr(pool_observer,'end_cycle'): pool_observer.end_cycle()
                atomic_checkpoint(sp,state)
                for ident in pending:
                    if notify_callback is None:
                        append_jsonl(jp,{'type':'notification_failed','identity':ident,'utc':now,'snapshot_sha256':digest,'status':'FAILED','reason':'notification callback unavailable'})
                        return 'NOTIFY_UNAVAILABLE'
                    try: notify_once(ident,digest,notify_callback)
                    except Exception as e:
                        append_jsonl(jp,{'type':'notification_failed','identity':ident,'utc':now,'snapshot_sha256':digest,'status':'FAILED','reason':f'{type(e).__name__}: {e}'})
                        return 'NOTIFY_FAILED'
                    append_jsonl(jp,{'type':'notification_sent','identity':ident,'utc':now,'snapshot_sha256':digest,'status':'SENT'})
                cycles+=1
                if max_cycles is not None and cycles>=max_cycles:return 'CYCLE_LIMIT'
                delay=min(interval,max(0,(dt.datetime.fromisoformat(CUTOFF.replace('Z','+00:00'))-dt.datetime.fromisoformat(clock().replace('Z','+00:00'))).total_seconds()))
                if delay<=0:return 'CUTOFF'
                time.sleep(delay)
        finally:
            append_jsonl(jp,{'type':'scheduler_stop','utc':clock(),'pid':os.getpid()})
            pp.write_text('')


def clock_utc(): return dt.datetime.now(dt.timezone.utc).isoformat().replace('+00:00','Z')


def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--run-dir',type=pathlib.Path); ap.add_argument('--fetch-once',action='store_true'); ap.add_argument('--state',type=pathlib.Path); ap.add_argument('--journal',type=pathlib.Path); ap.add_argument('--seed-raw',type=pathlib.Path); ap.add_argument('--start-scheduler',action='store_true'); ap.add_argument('--dry-notify',action='store_true'); args=ap.parse_args()
    rd=confined(args.run_dir or ROOT/'live')
    jp=args.journal or (rd/'events.jsonl')
    if args.seed_raw:
        if args.state is None: ap.error('--seed-raw requires --state')
        try: result=seed_raw(args.seed_raw,args.state,jp)
        except (ValueError,OSError,json.JSONDecodeError) as e: ap.error(str(e))
        print(json.dumps({'seed':result,'raw_sha256':hashlib.sha256(confined(args.seed_raw).read_bytes()).hexdigest()},sort_keys=True)); return
    if args.start_scheduler:
        if args.state is None: ap.error('--start-scheduler requires --state')
        if args.dry_notify: callback=dry_notify_callback
        else: callback=t2_notify_callback
        stop_callback=dry_stop_notify if args.dry_notify else lambda reason: subprocess.run(['/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-t2tools/bin/t2-notify',f'LC STOP reason={reason}'],check=True,timeout=15)
        from tools.lc_assets_rpc import make_pool_observer
        outcome=run_scheduler(rd,args.state,clock_utc,http_once,pool_observer=make_pool_observer(rd),notify_callback=callback,stop_notify=stop_callback,interval=600,journal_path=jp)
        if outcome in ('UNSEEDED_REFUSE','BASELINE_JOURNAL_MISMATCH'): ap.error(f'--start-scheduler refused: {outcome}')
        print(json.dumps({'scheduler_outcome':outcome,'cutoff_utc':CUTOFF,'interval_seconds':600,'rpc_request_cap_per_cycle':MAX_REQUESTS})); return
    if not args.fetch_once: ap.error('use --fetch-once, --seed-raw, or --start-scheduler')
    status,digest,rows=http_once(rd); print(json.dumps({'http_status':status,'raw_sha256':digest,'asset_count':len(rows)},sort_keys=True))

if __name__=='__main__': main()
