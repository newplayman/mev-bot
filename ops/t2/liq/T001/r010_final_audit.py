#!/usr/bin/env python3
"""Offline independent audit of archived R010 JSONL; never performs I/O."""
import collections, datetime as dt, hashlib, json, math, pathlib, re

BASE = pathlib.Path('/Volumes/My Passport/Local-Migrations/codex-t2/tmp/liq-r010-final-20261009T153442Z')
SOURCES = ('official', 'chainstack_main', 'chainstack_shadow', 'alchemy')
START = dt.datetime.fromisoformat('2026-10-09T15:39:16.222180+00:00')
STOP = dt.datetime.fromisoformat('2026-10-09T16:09:10.989636+00:00')
HARD = dt.datetime.fromisoformat('2026-10-09T16:09:15.989636+00:00')

def pct(xs, p):
    xs=sorted(xs)
    if not xs: return None
    rank=(len(xs)-1)*p; lo=math.floor(rank); hi=math.ceil(rank)
    return xs[lo]+(xs[hi]-xs[lo])*(rank-lo)

rows={s:[json.loads(x) for x in (BASE/'raw'/f'{s}.jsonl').read_text().splitlines()] for s in SOURCES}
summary=json.loads((BASE/'raw/summary.json').read_text())
out={'source_files':{},'per_source':{},'cohort':{},'firstseen':{},'deadline':{},'summary_diffs':[]}
headers={s:{} for s in SOURCES}; callvalues={s:{} for s in SOURCES}
allseen={s:{} for s in SOURCES}; nulls={s:[] for s in SOURCES}
for s, rr in rows.items():
    raw=BASE/'raw'/f'{s}.jsonl'; out['source_files'][s]={'sha256':hashlib.sha256(raw.read_bytes()).hexdigest(),'bytes':raw.stat().st_size,'rows':len(rr)}
    starts=sorted(float(r['start_mono']) for r in rr)
    gaps=[b-a for a,b in zip(starts,starts[1:])]
    max1=max((sum(t-starts[max(0,i-8)] < 1 for t in starts[max(0,i-8):i+1]) for i in range(len(starts))),default=0)
    methods=collections.Counter(r['method'] for r in rr)
    errors=collections.Counter(r['error_class'] for r in rr if r.get('error_class'))
    statuses=collections.Counter(str(r.get('http_status')) for r in rr)
    first=next(r for r in rr if r['method']=='eth_chainId')
    base_mono=float(first['start_mono'])-(dt.datetime.fromisoformat(first['start_utc'])-START).total_seconds()
    stop_mono=base_mono+(STOP-START).total_seconds()
    hard_mono=base_mono+(HARD-START).total_seconds()
    late_start=[r for r in rr if float(r['start_mono'])>stop_mono]
    late_complete=[r for r in rr if float(r['end_mono'])>hard_mono]
    bad_idflag=[r for r in rr if r.get('http_status')==200 and not r.get('valid_jsonrpc')]
    calls=[]
    for r in rr:
        if r['method']=='eth_call' and r.get('http_status')==200 and r.get('valid_jsonrpc') and r.get('error_class') is None and isinstance(r.get('result'),str) and re.fullmatch(r'0x[0-9a-fA-F]{64}',r['result']):
            calls.append(r['rtt_ms'])
        if r['method']=='eth_getBlockByNumber':
            h=int(r['params'][0],16)
            if r.get('http_status')==200 and r.get('valid_jsonrpc') and r.get('result') is None:
                nulls[s].append((h,float(r['start_mono'])))
            elif r.get('http_status')==200 and r.get('valid_jsonrpc') and isinstance(r.get('result'),dict):
                b=r['result']; valid=(b.get('number') and int(b['number'],16)==h and re.fullmatch(r'0x[0-9a-fA-F]{64}',b.get('hash','')))
                if valid:
                    headers[s][h]=b['hash'].lower(); allseen[s][h]=float(r['end_mono'])
    for r in rr:
        if r['method']=='eth_call' and r.get('http_status')==200 and r.get('valid_jsonrpc') and isinstance(r.get('result'),str) and re.fullmatch(r'0x[0-9a-fA-F]{64}',r['result']):
            h=int(r['params'][1],16); callvalues[s][h]=r['result'].lower()
    out['per_source'][s]={'methods':dict(methods),'http_status':dict(statuses),'errors':dict(errors),'min_method_start_gap_s':min(gaps),'max_starts_any_1s':max1,'late_starts_after_stop':len(late_start),'completes_after_hard':len(late_complete),'bad_jsonrpc_flag':len(bad_idflag),'valid_header_n':len(headers[s]),'valid_call_n':len(calls),'call_rtt_ms':{f'p{int(p*100)}':pct(calls,p) for p in (.5,.9,.99)},'null_n':len(nulls[s])}
common=set.intersection(*(set(headers[s]) for s in SOURCES))
exact={h for h in common if len({headers[s][h] for s in SOURCES})==1}
callcommon=set.intersection(*(set(callvalues[s]) for s in SOURCES))
agree={h for h in callcommon if len({callvalues[s][h] for s in SOURCES})==1}
out['cohort']={'common_valid_header_heights':len(common),'exact_common_hash_heights':len(exact),'conflicts':len(common-exact),'common_valid_call_heights':len(callcommon),'same_call_value':len(agree),'different_call_value':len(callcommon-agree)}
fsstats={s:[] for s in SOURCES}; bounds=collections.Counter()
for h in sorted(exact):
    seen={s:allseen[s][h] for s in SOURCES}; fastest=min(seen.values())
    for s in SOURCES:
        prior=[t for nh,t in nulls[s] if nh==h and t<=seen[s]]
        if prior: bounds[s,'bounded']+=1; bounds[s,'priornull']=bounds[s,'priornull']+1
        else: bounds[s,'unknown']+=1
        fsstats[s].append((seen[s]-fastest)*1000)
out['firstseen']={s:{'n':len(v),'p50_ms':pct(v,.5),'p90_ms':pct(v,.9),'p99_ms':pct(v,.99),'bounded_prior_null':bounds[s,'bounded'],'left_bound_unknown':bounds[s,'unknown']} for s,v in fsstats.items()}
out['deadline']={'request_stop_utc':STOP.isoformat(),'hard_utc':HARD.isoformat(),'summary_end_utc':summary['ended_utc'],'late_start_total':sum(x['late_starts_after_stop'] for x in out['per_source'].values()),'late_complete_total':sum(x['completes_after_hard'] for x in out['per_source'].values())}
for s in SOURCES:
    calc=out['per_source'][s]; sm=summary['counts'][s]
    if calc['methods']!=sm['methods']: out['summary_diffs'].append(f'{s}.methods')
    if calc['errors']!=sm['errors']: out['summary_diffs'].append(f'{s}.errors')
    if abs(calc['min_method_start_gap_s']-sm['min_method_start_gap_s'])>1e-9: out['summary_diffs'].append(f'{s}.min_gap')
print(json.dumps(out,indent=2,sort_keys=True))
