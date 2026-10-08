"""Bounded OP Morpho Blue Liquidate history scan via RpcPool/Blockscout PRO only."""
from __future__ import annotations
import hashlib, json, time
from datetime import datetime, timezone
from pathlib import Path
from research.base.rpc_pool import RpcPool

BASE = Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-004/OP-r015')
OLD = Path('/Volumes/My Passport/Local-Migrations/base-research-data/T-004/OP-r008')
ADDR = '0xce95AfbB8EA029495c66020883F87aaE8864AF92'
TOPIC = '0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41'.lower()
MAX_TOTAL_NEW_PAGES = 600
MAX_NEW_PAGES = MAX_TOTAL_NEW_PAGES  # continue from the 10-page checkpoint to cutoff/budget
MAX_BYTES = 300 * 1024 * 1024
FAIL_LIMIT = 3
DEADLINE = datetime(2026, 10, 9, 6, 0, 0, tzinfo=timezone.utc)

def utcnow(): return datetime.now(timezone.utc).isoformat()
def cursor_key(c): return json.dumps(c,sort_keys=True,separators=(',',':')) if c else None
def event_key(x): return (str(x.get('block_hash','')).lower(),str(x.get('transaction_hash','')).lower(),str(x.get('index','')).lower())
def event_payload(x): return (str(x.get('address',{}).get('hash','')).lower(),tuple(str(t).lower() for t in x.get('topics',[])),str(x.get('data','')).lower())
def event_time(x):
    value=x.get('block_timestamp')
    if not value:return None
    try:return int(datetime.fromisoformat(value.replace('Z','+00:00')).timestamp())
    except (TypeError,ValueError):return None

def write_json(path,obj):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(obj,indent=2,sort_keys=True))

def load_page(path):
    x=json.loads(path.read_text())
    return x.get('body',x)

def main():
    freeze=json.loads((BASE/'freeze.json').read_text())
    if freeze['address'].lower()!=ADDR.lower() or freeze['chain_id']!=10: raise SystemExit('freeze address/chain mismatch')
    state_path=BASE/'scan_state.json'
    fresh=BASE/'raw/page_0001.json'
    if not fresh.exists(): raise SystemExit('fresh head-tail raw page missing; do not rescan implicitly')
    if state_path.exists(): state=json.loads(state_path.read_text())
    else:
        old_cursor=json.loads((OLD/'raw/optimism_morpho_logs_page_04.json').read_text()).get('next_page_params')
        if not old_cursor: raise SystemExit('old page4 cursor missing')
        state={'created_utc':utcnow(),'freeze_file':str(BASE/'freeze.json'),'phase':'older_after_reused_page4',
          'next_cursor':old_cursor,'new_pro_pages':1,'consecutive_failures':0,'seen_cursors':[cursor_key(old_cursor)],
          'stop_reason':'checkpoint_initializing','budget_pages':MAX_TOTAL_NEW_PAGES,'raw_bytes_new':fresh.stat().st_size,
          'source_old_pages':[str(OLD/f'raw/optimism_morpho_logs_page_{n:02d}.json') for n in range(1,5)],
          'head_tail_page_request_id':json.loads((BASE/'meta/page_0001.json').read_text())['request_id']}
        write_json(state_path,state)
    # Backfill the request-attempt counter from durable page metadata on old checkpoints.
    if 'attempt_count' not in state:
        state['attempt_count']=len(list((BASE/'meta').glob('page_*.json')))+len(state.get('failures',[]))
        write_json(state_path,state)
    start=freeze['window_start_timestamp']; end=freeze['window_end_timestamp']; head=freeze['head']['block_number']
    # Preserve existing initial page and resume only from the old page4 cursor; the old four pages are reused offline.
    pool=RpcPool.from_env(env_path=Path.home()/'.config/mev-research/base_rpc.env',start_rps=0.1)
    try:
        while True:
            if datetime.now(timezone.utc) >= DEADLINE:
                state['stop_reason']='deadline_2026-10-09T06:00:00Z'; write_json(state_path,state); break
            if int(state.get('attempt_count',0)) >= MAX_TOTAL_NEW_PAGES:
                state['stop_reason']='600_total_pro_attempt_budget_reached'; write_json(state_path,state); break
            remaining=sum(p.stat().st_size for p in (BASE/'raw').glob('page_*.json'))
            if remaining>=MAX_BYTES:
                state['stop_reason']='300MB_data_cap'; write_json(state_path,state); break
            credit=json.loads(pool.ledger_path.with_name('provider_rate_state.json').read_text()).get('credits:blockscout_pro',{}) if pool.ledger_path else {}
            if credit.get('state')=='measured' and int(credit.get('remaining',0))<=20_000:
                state['stop_reason']='80pct_credit_guard_remaining_le_20k'; break
            cursor=state.get('next_cursor')
            if not cursor: state['stop_reason']='pagination_exhausted'; break
            ckey=cursor_key(cursor)
            if ckey in state.get('seen_cursors',[])[:-1]: state['stop_reason']='cursor_cycle'; break
            started=utcnow()
            # Persist the attempt before making the request; failures count toward the cap.
            state['attempt_count']=int(state.get('attempt_count',0))+1
            state['last_attempt_started_utc']=started
            write_json(state_path,state)
            try:
                response=pool.get_blockscout_pro_address_logs('optimism',ADDR,page=cursor,return_meta=True)
            except Exception as exc:
                state['consecutive_failures']=int(state.get('consecutive_failures',0))+1
                state.setdefault('failures',[]).append({'at_utc':utcnow(),'cursor':cursor,
                    'error_type':type(exc).__name__,'request_id':getattr(exc,'request_id',None),
                    'attempt_id':getattr(exc,'attempt_id',None)})
                state['stop_reason']='three_consecutive_source_failures' if state['consecutive_failures']>=FAIL_LIMIT else 'page_request_failed_checkpoint'
                write_json(state_path,state)
                if state['consecutive_failures']>=FAIL_LIMIT: break
                time.sleep(10)
                continue
            body=response['body']; index=int(state['new_pro_pages'])+1
            raw={'body':body,'provider':response.get('provider'),'request_id':response.get('request_id'),'attempt_id':response.get('attempt_id'),
                 'credits_remaining':response.get('credits_remaining'),'credits_used':response.get('credits_used'),
                 'credit_limit':response.get('credit_limit'),'credit_state':response.get('credit_state')}
            raw_bytes=json.dumps(raw,sort_keys=True,separators=(',',':')).encode()
            actual_raw_bytes=sum(p.stat().st_size for p in (BASE/'raw').glob('page_*.json'))
            if actual_raw_bytes+len(raw_bytes)>MAX_BYTES:
                state['stop_reason']='300MB_data_cap_before_write'; write_json(state_path,state); break
            raw_path=BASE/f'raw/page_{index:04d}.json'
            raw_path.write_bytes(raw_bytes) # persist the complete response before parsing/indexing
            items=body.get('items',[]); new_cursor=body.get('next_page_params')
            frozen_items=[]; eligible=[]; over_head=0; no_timestamp=0
            for item in items:
                t=event_time(item)
                if t is None: no_timestamp+=1
                if int(item.get('block_number',0))>head or (t is not None and t>end): over_head+=1
                if t is not None and start<=t<=end and int(item.get('block_number',0))<=head:
                    eligible.append(item)
                if t is not None and t<start: frozen_items.append(item)
            meta={'page':index,'request_started_utc':started,'response_received_utc':utcnow(),'input_cursor':cursor,
              'next_page_params':new_cursor,'request_id':raw['request_id'],'attempt_id':raw['attempt_id'],'provider':raw['provider'],
              'raw_sha256':hashlib.sha256(raw_bytes).hexdigest(),'raw_bytes':len(raw_bytes),'returned_items':len(items),
              'canonical_liquidate_matches_unwindowed':sum(TOPIC in [str(t).lower() for t in i.get('topics',[])] for i in items),
              'window_eligible_items':len(eligible),'window_liquidate_matches':sum(TOPIC in [str(t).lower() for t in i.get('topics',[])] for i in eligible),
              'items_above_frozen_head_or_time':over_head,'items_missing_timestamp':no_timestamp,
              'min_block':min((int(i.get('block_number',0)) for i in items),default=None),'max_block':max((int(i.get('block_number',0)) for i in items),default=None),
              'credits_remaining':raw['credits_remaining'],'credits_used':raw['credits_used'],'credit_limit':raw['credit_limit'],'credit_state':raw['credit_state']}
            write_json(BASE/f'meta/page_{index:04d}.json',meta)
            state['new_pro_pages']=index; state['raw_bytes_new']=int(state.get('raw_bytes_new',0))+len(raw_bytes)
            state['consecutive_failures']=0; state['next_cursor']=new_cursor; state.setdefault('seen_cursors',[])
            nkey=cursor_key(new_cursor)
            if nkey is not None: state['seen_cursors'].append(nkey)
            state['last_page_meta']=meta; state['stop_reason']='scan_running_to_30day_boundary_or_budget'
            write_json(state_path,state)
            print(json.dumps({'checkpoint_progress_pages':index,'request_id':meta['request_id'],'liquidate_hits':meta['window_liquidate_matches'],'credits_remaining':meta['credits_remaining'],'cursor':new_cursor}),flush=True)
            if nkey and nkey in state['seen_cursors'][:-1]: state['stop_reason']='cursor_cycle'; write_json(state_path,state); break
            if frozen_items and not any((event_time(i) is not None and event_time(i)>=start) for i in items):
                state['stop_reason']='30day_lower_boundary_reached'; write_json(state_path,state); break
            if not new_cursor: state['stop_reason']='pagination_exhausted'; write_json(state_path,state); break
        # Rebuild event-key coverage from immutable old pages plus all new raw pages, never union conflicting payloads silently.
        seen={}; duplicate=0; conflict=0; matches=0; eligible_count=0; missing_ts=0; after_head=0
        paths=[OLD/f'raw/optimism_morpho_logs_page_{n:02d}.json' for n in range(1,5)]+sorted((BASE/'raw').glob('page_*.json'))
        for path in paths:
            obj=load_page(path)
            for item in obj.get('items',[]):
                key=event_key(item); t=event_time(item)
                if t is None: missing_ts+=1
                if int(item.get('block_number',0))>head or (t is not None and t>end): after_head+=1; continue
                if t is None or not (start<=t<=end): continue
                eligible_count+=1
                if TOPIC in [str(z).lower() for z in item.get('topics',[])]: matches+=1
                if key in seen:
                    duplicate+=1
                    if event_payload(seen[key])!=event_payload(item): conflict+=1
                else: seen[key]=item
        state.update({'coverage_summary_utc':utcnow(),'freeze_head':head,'window_start_timestamp':start,'window_end_timestamp':end,
          'existing_plus_new_window_unique_eventkeys':len(seen),'existing_plus_new_window_duplicate_rows':duplicate,
          'conflicting_duplicate_eventkeys':conflict,'window_liquidate_topic_rows_including_duplicates':matches,
          'window_raw_log_rows_including_duplicates':eligible_count,'items_above_freeze_excluded':after_head,
          'raw_bytes_new':sum(p.stat().st_size for p in (BASE/'raw').glob('page_*.json')),
          'new_pages_saved':len(list((BASE/'raw').glob('page_*.json'))),'coverage_stop_reason':state.get('stop_reason')})
        write_json(state_path,state)
        snapshot={'generated_utc':utcnow(),'freeze_head':head,'window_start_timestamp':start,'window_end_timestamp':end,
          'new_pages_saved':state.get('new_pages_saved'),'raw_bytes_new':state.get('raw_bytes_new'),
          'window_raw_log_rows_including_duplicates':state.get('window_raw_log_rows_including_duplicates'),
          'window_unique_eventkeys':state.get('existing_plus_new_window_unique_eventkeys'),
          'duplicate_rows':state.get('existing_plus_new_window_duplicate_rows'),
          'liquidate_topic_rows':state.get('window_liquidate_topic_rows_including_duplicates'),
          'conflicting_duplicate_eventkeys':state.get('conflicting_duplicate_eventkeys'),
          'next_cursor':state.get('next_cursor'),'stop_reason':state.get('stop_reason')}
        write_json(BASE/f"checkpoint_{int(state.get('new_pages_saved',0)):04d}.json",snapshot)
        print(json.dumps({k:state.get(k) for k in ('new_pages_saved','raw_bytes_new','window_raw_log_rows_including_duplicates','existing_plus_new_window_unique_eventkeys','window_liquidate_topic_rows_including_duplicates','conflicting_duplicate_eventkeys','next_cursor','last_page_meta','stop_reason','coverage_stop_reason')},indent=2))
    finally: pool.close()
if __name__=='__main__':main()
