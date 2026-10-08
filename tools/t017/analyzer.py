#!/usr/bin/env python3
"""Offline JSONL analyzer. No network access and no source inference."""
import argparse, bisect, csv, json, math, os, statistics
from collections import Counter

def read_jsonl(path):
    rows=[]
    with open(path,encoding="utf8") as f:
        for line_no,line in enumerate(f,1):
            try: rows.append(json.loads(line))
            except Exception: rows.append({"kind":"invalid_line","line":line_no})
    return rows

def pearson(xs,ys):
    if len(xs)<3:return None
    mx=sum(xs)/len(xs);my=sum(ys)/len(ys);a=sum((x-mx)**2 for x in xs);b=sum((y-my)**2 for y in ys)
    if a<=1e-18 or b<=1e-18:return None
    return sum((x-mx)*(y-my) for x,y in zip(xs,ys))/math.sqrt(a*b)

def analyze(rows):
    feed=[r for r in rows if r.get("kind")=="feed"]; heads=[r for r in rows if r.get("kind")=="head"]
    metrics=[r for r in rows if r.get("kind")=="metric"]; conns=[r for r in rows if r.get("kind")=="connection"]
    unique_heads=[]; seen_heads=set(); height_hashes={}
    for h in heads:
        block=h.get("block"); hh=str(h.get("hash","")).lower()
        if isinstance(block,int):height_hashes.setdefault(block,set()).add(hh)
        key=(block,hh)
        if key not in seen_heads:seen_heads.add(key);unique_heads.append(h)
    same_height_reorgs=sum(max(0,len(v)-1) for v in height_hashes.values())
    ambiguous_heights={b for b,hs in height_hashes.items() if len(hs)>1}
    # A sequence can map only to a same-valued block as an explicitly labeled fallback assumption.
    by_hash={}; by_seq={}; explicit_seq=set(); hash_conflicts=0
    for f in feed:
        h=f.get("block_hash")
        if h:by_hash.setdefault(str(h).lower(),[]).append(f);explicit_seq.add(f.get("seq"))
        by_seq.setdefault(f.get("seq"),[]).append(f)
    for values in list(by_hash.values())+list(by_seq.values()):values.sort(key=lambda x:x.get("mono_ns",0))
    earliest_hash={k:v[0] for k,v in by_hash.items()};earliest_seq={k:v[0] for k,v in by_seq.items()}
    paired=[]; hash_pairs=seq_pairs=0; used_feed=set()
    for h in unique_heads:
        if h.get("block") in ambiguous_heights:continue
        f=earliest_hash.get(str(h.get("hash","")).lower()) if h.get("hash") else None
        if f:
            if id(f) in used_feed:continue
            hash_pairs+=1; used_feed.add(id(f))
        else:
            fs=by_seq.get(h.get("block"),[])
            # Never apply seq fallback when same sequence has an explicit conflicting hash.
            if h.get("block") in explicit_seq:
                hash_conflicts+=1; continue
            f=earliest_seq.get(h.get("block")) if fs else None
            if f and id(f) in used_feed:continue
            if f:seq_pairs+=1;used_feed.add(id(f))
        if f:
            paired.append({"block":h.get("block"),"hash":h.get("hash"),"parent_hash":h.get("parent_hash"),"head_mono_ns":h.get("mono_ns"),"feed_mono_ns":f.get("mono_ns"),"head_minus_feed_ms":(h.get("mono_ns",0)-f.get("mono_ns",0))/1e6,"pair_method":"hash" if f.get("block_hash") else "seq_offset0_assumption","feed_seq":f.get("seq"),"head_epoch":h.get("epoch"),"feed_epoch":f.get("epoch")})
    blocks=[r.get("block") for r in unique_heads if isinstance(r.get("block"),int)]
    outorder=sum(1 for a,b in zip(blocks,blocks[1:]) if b<a)
    gaps=sum(max(0,b-a-1) for a,b in zip(blocks,blocks[1:]) if b>a)
    reorgs=0
    for a,b in zip(unique_heads,unique_heads[1:]):
        if isinstance(a.get("block"),int) and isinstance(b.get("block"),int) and b["block"]==a["block"]+1 and b.get("parent_hash") and a.get("hash") and b["parent_hash"].lower()!=a["hash"].lower():reorgs+=1
    deltas=[x["head_minus_feed_ms"] for x in paired]; n=len(deltas)
    sorted_d=sorted(deltas)
    stats={"n":n,"mean_ms":statistics.mean(deltas) if n else None,"median_ms":statistics.median(deltas) if n else None,"min_ms":min(deltas) if n else None,"max_ms":max(deltas) if n else None,"p95_ms":sorted_d[min(len(sorted_d)-1,int(.95*(len(sorted_d)-1)))] if n else None,"positive_count":sum(x>0 for x in deltas),"negative_count":sum(x<0 for x in deltas),"zero_count":sum(x==0 for x in deltas)}
    ordered_metrics=sorted((m for m in metrics if isinstance(m.get("mono_ns"),int)),key=lambda x:x["mono_ns"])
    metric_times=[m["mono_ns"] for m in ordered_metrics]
    for p in paired:
        idx=bisect.bisect_right(metric_times,p["head_mono_ns"])-1 if p.get("head_mono_ns") is not None else -1
        m=ordered_metrics[idx] if idx>=0 else None
        p["metric_age_ms"]=(p["head_mono_ns"]-m["mono_ns"])/1e6 if m else None
        p["metric_missing"]=m is None or not m.get("ok",False) or p["metric_age_ms"]>1000
        p["source_label_missing"]=not bool(m and m.get("source_aliases"))
    # Test whether >=100ms latency samples covary with changes in arb_feed_sources gauge.
    source_series=[]
    gauge_names=sorted({k.split("#",1)[0] for m in ordered_metrics for k,v in (m.get("metrics") or {}).items() if k in ("arb_feed_sources_connected","arb_feed_sources_disconnected") or k.startswith(("arb_feed_sources_connected#","arb_feed_sources_disconnected#")) if isinstance(v,(int,float))})
    bylag={}; overall_n=0
    for gauge in gauge_names:
        bylag[gauge]={}
        for lag in (100,250,500,1000):
            xs=[];ys=[]
            for p in paired:
                if p["head_minus_feed_ms"]<100 or p.get("head_mono_ns") is None:continue
                head_t=p["head_mono_ns"];target=head_t-lag*1_000_000
                before_i=bisect.bisect_right(metric_times,target)-1;after_i=bisect.bisect_right(metric_times,head_t)-1
                if before_i<0 or after_i<0:continue
                before=ordered_metrics[before_i];after=ordered_metrics[after_i]
                if head_t-before["mono_ns"]>1_000_000_000 or head_t-after["mono_ns"]>1_000_000_000:continue
                # A lag-window delta requires an observed sample on each side of target.
                if after["mono_ns"]<=target or not before.get("ok") or not after.get("ok"):continue
                bm=before.get("metrics") or {};am=after.get("metrics") or {}
                bv=sum(v for k,v in bm.items() if (k==gauge or k.startswith(gauge+"#")) and isinstance(v,(int,float)))
                av=sum(v for k,v in am.items() if (k==gauge or k.startswith(gauge+"#")) and isinstance(v,(int,float)))
                if not any(k==gauge or k.startswith(gauge+"#") for k in bm) or not any(k==gauge or k.startswith(gauge+"#") for k in am):continue
                xs.append(p["head_minus_feed_ms"]);ys.append(av-bv)
            corr=pearson(xs,ys);overall_n=max(overall_n,len(xs))
            bylag[gauge][str(lag)]={"n":len(xs),"latency_ms_mean":statistics.mean(xs) if xs else None,"gauge_delta_mean":statistics.mean(ys) if ys else None,"pearson_r":corr,"status":"UNKNOWN" if len(xs)<20 else ("DEGENERATE" if corr is None else "OBSERVED")}
    corr_status="UNKNOWN" if not bylag or overall_n<20 else ("DEGENERATE" if all(v["status"]!="OBSERVED" for g in bylag.values() for v in g.values()) else "OBSERVED")
    ended=any(r.get("kind")=="end" and r.get("complete") for r in rows); dropped=max([r.get("queue_dropped",0) or 0 for r in rows if isinstance(r.get("queue_dropped",0),(int,float))] or [0])
    missing=sum(1 for x in paired if x["metric_missing"]); censored=sum(1 for r in rows if r.get("kind")=="connection" and r.get("state")=="disconnected")
    feed_seqs=[r.get("seq") for r in feed if isinstance(r.get("seq"),int)];ordered_seqs=[r.get("seq") for r in sorted(feed,key=lambda x:x.get("mono_ns",0)) if isinstance(r.get("seq"),int)]
    feed_dup=sum(max(0,n-1) for n in Counter(feed_seqs).values())
    feed_oo=sum(1 for a,b in zip(ordered_seqs,ordered_seqs[1:]) if b<a)
    feed_gaps=sum(max(0,b-a-1) for a,b in zip(ordered_seqs,ordered_seqs[1:]) if b>a)
    ends=[r for r in rows if r.get("kind")=="end"];end=ends[-1] if ends else {};coverage={"feed_messages":len(feed),"feed_seq_min":min(feed_seqs) if feed_seqs else None,"feed_seq_max":max(feed_seqs) if feed_seqs else None,"feed_duplicate_sequences":feed_dup,"feed_out_of_order":feed_oo,"feed_sequence_gaps_total":feed_gaps,"feed_unmatched_messages":len(feed)-len(used_feed),"heads":len(heads),"head_block_min":min(blocks) if blocks else None,"head_block_max":max(blocks) if blocks else None,"unpaired_heads":len(unique_heads)-n,"unique_heads":len(unique_heads),"same_height_different_hash_reorgs":same_height_reorgs,"paired":n,"hash_pairs":hash_pairs,"seq_offset0_pairs":seq_pairs,"hash_conflicts":hash_conflicts,"duplicate_heads":len(heads)-len(unique_heads),"out_of_order_heads":outorder,"head_gaps_total":gaps,"reorg_parent_mismatches":reorgs,"connection_epochs":{k:len(set(r.get("epoch") for r in conns if r.get("channel")==k)) for k in ("feed","head")},"connection_disconnect_events":censored,"channels_active_at_stop":end.get("channels_active_at_stop"),"feed_right_censored":not bool((end.get("channels_active_at_stop") or {}).get("feed")),"head_right_censored":not bool((end.get("channels_active_at_stop") or {}).get("head")),"metric_samples":len(metrics),"paired_metric_missing":missing,"paired_source_label_missing":sum(x["source_label_missing"] for x in paired),"queue_dropped_max":dropped,"complete_end_record":ended,"invalid_lines":sum(r.get("kind")=="invalid_line" for r in rows)}
    active=end.get("channels_active_at_stop") or {};starts=[r for r in rows if r.get("kind")=="start"];start_mono=starts[0].get("started_mono_ns") if starts else None;feed_times=[r.get("mono_ns") for r in feed if isinstance(r.get("mono_ns"),int)];head_times=[r.get("mono_ns") for r in heads if isinstance(r.get("mono_ns"),int)]
    coverage.update({"feed_first_mono_ns":min(feed_times) if feed_times else None,"feed_last_mono_ns":max(feed_times) if feed_times else None,"head_first_mono_ns":min(head_times) if head_times else None,"head_last_mono_ns":max(head_times) if head_times else None,"feed_right_censored":bool(active.get("feed")),"head_right_censored":bool(active.get("head")),"feed_outage_open_at_stop":bool(ends and not active.get("feed")),"head_outage_open_at_stop":bool(ends and not active.get("head")),"end_record_present":bool(ends),"capture_exit_censored":not bool(ends),"feed_missing_at_capture_start":not bool(feed_times) or bool(start_mono and min(feed_times)>start_mono),"head_missing_at_capture_start":not bool(head_times) or bool(start_mono and min(head_times)>start_mono)})
    if same_height_reorgs or hash_conflicts or reorgs or gaps or feed_gaps or feed_oo or dropped or censored or coverage["invalid_lines"]: verdict="DEGRADED"
    elif n<20 or not ended or missing:verdict="UNKNOWN"
    else:verdict="OBSERVED"
    conclusion=f"{verdict}: {n} paired blocks ({hash_pairs} hash, {seq_pairs} seq-offset-0 assumption); median head-minus-feed {stats['median_ms']} ms; {hash_conflicts} hash conflicts, {gaps} missing head blocks, {dropped} queue drops."
    return {"schema":"t017-summary-v1","verdict":verdict,"conclusion":conclusion,"sequence_to_block_mapping_assumption":"offset0; fallback is explicit assumption only and does not prove canonical identity","pairing_priority":"canonical_hash_then_seq_offset0_if_no_explicit_hash","latency_ms":stats,"coverage":coverage,"metric_join":{"rule":"latest metric sample with mono_ns <= paired head mono_ns; future samples excluded; age >1000ms is missing","arb_feed_gauge_names":gauge_names,"source_gauge_correlation":{"status":corr_status,"minimum_n":20,"lags_ms":bylag,"interpretation":"association only; does not identify which feed source was used"}},"limitations":["Feed source use cannot be inferred from timing correlation.","Sequence offset zero is an assumption; only hash pairs compare canonical identifiers.","Negative findings are acceptable and expected; no result is upgraded by wording."]}, paired

def main():
    p=argparse.ArgumentParser();p.add_argument("input");p.add_argument("--out",required=True);args=p.parse_args(); rows=read_jsonl(args.input); summary,paired=analyze(rows);os.makedirs(args.out,exist_ok=True)
    with open(os.path.join(args.out,"summary.json"),"w",encoding="utf8") as f:json.dump(summary,f,indent=2,sort_keys=True);f.write("\n")
    with open(os.path.join(args.out,"blocks.csv"),"w",newline="",encoding="utf8") as f:
        fields=list(paired[0]) if paired else ["block","hash","head_minus_feed_ms","pair_method"];w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(paired)
    with open(os.path.join(args.out,"blocks.jsonl"),"w",encoding="utf8") as f:
        for row in paired:f.write(json.dumps(row,separators=(",",":"))+"\n")
    print(json.dumps({"out":os.path.abspath(args.out),"verdict":summary["verdict"],"paired":summary["latency_ms"]["n"],"conclusion":summary["conclusion"]},ensure_ascii=False))
if __name__=="__main__":main()
