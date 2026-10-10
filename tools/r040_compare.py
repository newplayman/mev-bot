#!/usr/bin/env python3
"""Compare R040 Rust events with the repository R029 decoder/provider oracle."""
import argparse, collections, gzip, hashlib, json
from pathlib import Path
from tools import r029_offline_decoder as decoder
from scripts.liq_wsnet.r028_feed_provider import signed_tx_fields

def canonical(rows):
    values=sorted((str(x['tx_hash']).lower(),str(x['to']).lower(),str(x['selector']).lower(),int(x['seq'])) for x in rows)
    return values

def main():
    p=argparse.ArgumentParser();p.add_argument('--raw',required=True);p.add_argument('--registry',required=True);p.add_argument('--rust',required=True);p.add_argument('--out',required=True);a=p.parse_args()
    reg=json.load(open(a.registry))['trusted_router_selectors'];reg={k.lower():{x.lower() for x in v} for k,v in reg.items()}
    py=[];seen=set(); frames=txs=decode_errors=0; error_types=collections.Counter()
    with gzip.open(a.raw,'rb') as f:
        for idx,raw in decoder.stream_length_prefixed_frames(f):
            frames+=1;d=decoder.decode_single_frame(raw,idx)
            if d.decode_status=='DECODE_FAILED': decode_errors+=1; error_types['frame_decode_failed']+=1; continue
            for m in d.messages:
                for tx in m.txs:
                    txs+=1
                    try: to,calldata,_=signed_tx_fields(tx.raw_bytes)
                    except (TypeError,ValueError) as e: decode_errors+=1; error_types[str(e)]+=1; continue
                    sel=calldata[:10].lower() if len(calldata)>=10 else '0x'
                    if sel not in reg.get(to.lower(),set()) or tx.tx_hash.lower() in seen:continue
                    seen.add(tx.tx_hash.lower());py.append({'seq':m.sequence_number,'tx_hash':tx.tx_hash.lower(),'to':to.lower(),'selector':sel,'calldata':calldata.lower()})
    rust=json.load(open(a.rust));
    rkeys=canonical(rust['events']);pkeys=canonical(py)
    rc=collections.Counter(rkeys);pc=collections.Counter(pkeys)
    only_r=list((rc-pc).elements());only_p=list((pc-rc).elements())
    payload={'raw_sha256':hashlib.sha256(Path(a.raw).read_bytes()).hexdigest(),'registry_sha256':hashlib.sha256(Path(a.registry).read_bytes()).hexdigest(),'frames_python':frames,'frames_rust':rust['frame_count'],'txs_python':txs,'txs_rust':rust['tx_count'],'eligible_python':len(py),'eligible_rust':len(rust['events']),'unique_python':len(seen),'unique_rust':rust['unique_count'],'decode_errors_python':decode_errors,'decode_errors_rust':rust['decode_errors'],'decode_error_types_python':dict(sorted(error_types.items())),'decode_error_types_rust':rust.get('decode_error_types',{}),'python_events_sha256':hashlib.sha256(json.dumps(pkeys,separators=(',',':')).encode()).hexdigest(),'rust_events_sha256':hashlib.sha256(json.dumps(rkeys,separators=(',',':')).encode()).hexdigest(),'rust_only_count':len(only_r),'python_only_count':len(only_p),'rust_only':only_r,'python_only':only_p,'pass':not only_r and not only_p and frames==rust['frame_count'] and txs==rust['tx_count'] and dict(sorted(error_types.items()))==rust.get('decode_error_types',{})}
    Path(a.out).write_text(json.dumps(payload,indent=2,sort_keys=True)+'\n');print(json.dumps({k:v for k,v in payload.items() if k not in ('rust_only','python_only')},sort_keys=True))
    return 0 if payload['pass'] else 1
if __name__=='__main__':raise SystemExit(main())
