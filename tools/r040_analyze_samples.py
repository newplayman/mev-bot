#!/usr/bin/env python3
"""Recompute R040b latency and absolute-schedule quantiles from raw JSONL."""
import argparse, json
from pathlib import Path

def pct(xs, p):
    if not xs: return None
    ys=sorted(int(x) for x in xs)
    return ys[max(0,min(len(ys)-1,(len(ys)*p+99)//100-1))]

def main():
    ap=argparse.ArgumentParser();ap.add_argument('--samples',required=True);ap.add_argument('--out');a=ap.parse_args()
    rows=[json.loads(x) for x in Path(a.samples).open() if x.strip()]
    events=[x for x in rows if x['kind']=='event'];frames=[x for x in rows if x['kind']=='frame']
    offsets=[x['schedule_offset_ns'] for x in frames if x.get('schedule_offset_ns') is not None]
    late=[x['schedule_lateness_ns'] for x in frames if x.get('schedule_lateness_ns') is not None]
    total=[x['python_arrival_to_consume_ns'] for x in events]
    queue=[x['python_receive_monotonic_ns']-x['match_monotonic_ns'] for x in events]
    json_parse=[x['python_json_parse_ns'] for x in events if x.get('python_json_parse_ns') is not None]
    post_parse=[x['python_after_parse_to_consume_ns'] for x in events if x.get('python_after_parse_to_consume_ns') is not None]
    decode=[x['decode_monotonic_ns']-x['recv_monotonic_ns'] for x in events]
    match=[x['match_monotonic_ns']-x['decode_monotonic_ns'] for x in events]
    frame=[x['rust_recv_to_match_ns'] for x in frames]
    doc={'sample_file':str(Path(a.samples)),'event_n':len(events),'event_unique_seq_hash_n':len({(x['seq'],x['tx_hash']) for x in events}),'frame_n':len(frames),'event_python_arrival_to_consume_p50_p99_ns':[pct(total,50),pct(total,99)],'event_python_after_rust_match_p50_p99_ns':[pct(queue,50),pct(queue,99)],'event_python_json_parse_p50_p99_ns':[pct(json_parse,50),pct(json_parse,99)],'event_python_after_parse_to_consume_p50_p99_ns':[pct(post_parse,50),pct(post_parse,99)],'event_rust_recv_to_decode_p50_p99_ns':[pct(decode,50),pct(decode,99)],'event_rust_decode_to_match_p50_p99_ns':[pct(match,50),pct(match,99)],'frame_rust_recv_to_match_p50_p99_ns':[pct(frame,50),pct(frame,99)],'schedule_offset_span_ns':max(offsets)-min(offsets) if offsets else None,'schedule_lateness_p50_p99_max_ns':[pct(late,50),pct(late,99),max(late) if late else None]}
    out=json.dumps(doc,sort_keys=True,indent=2)+'\n'
    if a.out: Path(a.out).write_text(out)
    print(out,end='')
    if not events or not frames or len(offsets)!=len(frames) or len(late)!=len(frames): return 1
    return 0
if __name__=='__main__': raise SystemExit(main())
