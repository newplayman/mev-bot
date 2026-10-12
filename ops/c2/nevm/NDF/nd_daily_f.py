#!/usr/bin/env python3
"""ND-F daily summary straight from samples.jsonl (nds/nd_daily.py mis-parses the F schema). usage: nd_daily_f.py <F_dir> [YYYY-MM-DD]"""
import json,statistics as st,sys
d0=sys.argv[1]; day=sys.argv[2] if len(sys.argv)>2 else None
n=valid=0; nets=[]; pos=0; run=best=0
for l in open(d0+'/samples.jsonl'):
    try: d=json.loads(l)
    except Exception: continue
    if day and not d.get('utc','').startswith(day): continue
    n+=1
    for m in d.get('markets',[]):
        nb=m.get('net_bps')
        if isinstance(nb,(int,float)):
            valid+=1; nets.append(nb)
            if nb>0: pos+=1; run+=1; best=max(best,run)
            else: run=0
s=sorted(nets) or [float("nan")]
print(f"ND-F {day or 'ALL'} | n={n} valid={valid} | net>0={pos} ({100*pos/max(valid,1):.3f}%) maxrun={best} | net_bps min/med/p99/max={s[0]:.1f}/{st.median(s):.1f}/{s[int(.99*len(s))]:.1f}/{s[-1]:.1f}")
