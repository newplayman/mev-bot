#!/usr/bin/env python3
"""Consume one offline Rust replay over AF_UNIX and record arrival-to-Python latency."""
import argparse, json, statistics, time
from pathlib import Path
try:
    from scripts.liq_wsnet.r040_sidecar_provider import RustSidecarTriggerSource
except ModuleNotFoundError:
    from r040_sidecar_provider import RustSidecarTriggerSource

def pct(xs,p):
    if not xs:return None
    ys=sorted(xs);return ys[max(0,min(len(ys)-1,(len(ys)*p+99)//100-1))]
def main():
    ap=argparse.ArgumentParser();ap.add_argument('--socket',required=True);ap.add_argument('--rust-result',required=True);ap.add_argument('--out',required=True);ap.add_argument('--samples-out');ap.add_argument('--timeout',type=float,default=1800);a=ap.parse_args()
    src=RustSidecarTriggerSource(a.socket);src.connect(timeout=5)
    lats=[];python_queue=[];python_json=[];python_post_parse=[];rust_decode=[];rust_match=[];samples=[];events=0;started=time.monotonic_ns();eof=False
    try:
        while True:
            row=src.next_event(time.monotonic()+a.timeout)
            if row is None:eof=True;break
            events+=1;lats.append(row['queue_dequeue_mono_ns']-row['recv_monotonic_ns']);python_queue.append(row['queue_dequeue_mono_ns']-row['match_monotonic_ns']);python_json.append(row['python_json_parse_done_monotonic_ns']-row['python_record_ready_monotonic_ns']);python_post_parse.append(row['queue_dequeue_mono_ns']-row['python_json_parse_done_monotonic_ns']);rust_decode.append(row['decode_monotonic_ns']-row['recv_monotonic_ns']);rust_match.append(row['match_monotonic_ns']-row['decode_monotonic_ns'])
            samples.append({'kind':'event','seq':row['seq'],'tx_hash':row['tx_hash'],'recv_monotonic_ns':row['recv_monotonic_ns'],'decode_monotonic_ns':row['decode_monotonic_ns'],'match_monotonic_ns':row['match_monotonic_ns'],'python_record_ready_monotonic_ns':row['python_record_ready_monotonic_ns'],'python_json_parse_done_monotonic_ns':row['python_json_parse_done_monotonic_ns'],'python_receive_monotonic_ns':row['queue_dequeue_mono_ns'],'python_json_parse_ns':python_json[-1],'python_after_parse_to_consume_ns':python_post_parse[-1],'python_arrival_to_consume_ns':lats[-1],'schedule_offset_ns':row.get('schedule_offset_ns'),'schedule_lateness_ns':row.get('schedule_lateness_ns')})
    finally:src.close()
    doc=json.load(open(a.rust_result));fm=[int(x['recv_to_match_ns']) for x in doc['frame_metrics']]
    eof=eof and src._end and src._error is None
    lateness=[int(x['schedule_lateness_ns']) for x in doc['frame_metrics'] if x.get('schedule_lateness_ns') is not None];offsets=[int(x['schedule_offset_ns']) for x in doc['frame_metrics'] if x.get('schedule_offset_ns') is not None]
    result={'protocol':'newline JSON over AF_UNIX','mode':'offline replay with explicit normal END; raw R029 arrival schedule when supplied','frames':doc['frame_count'],'frame_sample_n':len(fm),'rust_frame_recv_to_match_p50_ns':pct(fm,50),'rust_frame_recv_to_match_p99_ns':pct(fm,99),'rust_zero_match_frames_in_denominator':True,'rust_matched_event_count':doc['eligible_count'],'python_received_event_count':events,'python_event_latency_sample_n':len(lats),'python_frame_arrival_to_event_receive_p50_ns':pct(lats,50),'python_frame_arrival_to_event_receive_p99_ns':pct(lats,99),'python_delivery_after_rust_match_p50_ns':pct(python_queue,50),'python_delivery_after_rust_match_p99_ns':pct(python_queue,99),'python_json_parse_p50_ns':pct(python_json,50),'python_json_parse_p99_ns':pct(python_json,99),'python_after_parse_to_consume_p50_ns':pct(python_post_parse,50),'python_after_parse_to_consume_p99_ns':pct(python_post_parse,99),'rust_recv_to_decode_event_p50_ns':pct(rust_decode,50),'rust_recv_to_decode_event_p99_ns':pct(rust_decode,99),'rust_decode_to_match_event_p50_ns':pct(rust_match,50),'rust_decode_to_match_event_p99_ns':pct(rust_match,99),'schedule_span_ns':max(offsets)-min(offsets) if offsets else None,'schedule_lateness_p50_ns':pct(lateness,50),'schedule_lateness_p99_ns':pct(lateness,99),'schedule_lateness_max_ns':max(lateness) if lateness else None,'python_mean_ns':round(statistics.fmean(lats)) if lats else None,'latest_seen_seq':src.latest_seen_seq,'rust_unique_event_count':doc['unique_count'],'normal_replay_end':eof,'wall_elapsed_ns':time.monotonic_ns()-started}
    for f in doc['frame_metrics']:
        samples.append({'kind':'frame','seq':f.get('seq'),'recv_monotonic_ns':f['recv_monotonic_ns'],'decode_monotonic_ns':f.get('decode_monotonic_ns'),'match_monotonic_ns':f['match_monotonic_ns'],'rust_recv_to_match_ns':f['recv_to_match_ns'],'schedule_offset_ns':f.get('schedule_offset_ns'),'schedule_lateness_ns':f.get('schedule_lateness_ns')})
    if a.samples_out: Path(a.samples_out).write_text(''.join(json.dumps(x,separators=(',',':'))+'\n' for x in samples))
    Path(a.out).write_text(json.dumps(result,indent=2,sort_keys=True)+'\n');print(json.dumps(result,sort_keys=True))
    if not eof or events!=doc['eligible_count'] or len(fm)!=doc['frame_count']:return 1
    return 0
if __name__=='__main__':raise SystemExit(main())
