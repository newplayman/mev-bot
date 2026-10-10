#!/usr/bin/env python3
"""Bounded G018 Swap-log collection and raw-feed tx-hash reaction analysis."""
from __future__ import annotations

import argparse
import base64
from datetime import datetime, timezone
import gzip
import hashlib
import json
import os
import statistics
import sys
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

from Crypto.Hash import keccak
from eth_account import Account

START, END = 84461901, 84479378
TOPICS = {
    "V2": "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822",
    "V3": "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67",
    "V4": "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f",
}
V4_MANAGER = "0x8366a39cc670b4001a1121b8f6a443a643e40951"
ENDPOINT = "https://rpc.mainnet.chain.robinhood.com"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def rawtxs(l2msg_b64: str, decoder):
    import base64
    raw = base64.b64decode(l2msg_b64, validate=False)
    kinds, unsupported = {}, {}
    return decoder._decode_l2_message_bytes(raw, kinds, unsupported), kinds, unsupported


def extract_raw_transactions(frame: bytes, decoder):
    doc = json.loads(frame)
    out = []
    for msg in doc.get("messages", []):
        seq = msg.get("sequenceNumber")
        try:
            l2 = msg["message"]["message"]["l2Msg"]
            payloads, kinds, unsupported = rawtxs(l2, decoder)
            for raw in payloads:
                if raw:
                    k = keccak.new(digest_bits=256); k.update(raw)
                    raw_hash = "0x" + k.hexdigest()
                    recovered = Account.recover_transaction(raw)
                    out.append({"seq": seq, "tx_hash": raw_hash, "sender": recovered.lower()})
        except Exception:
            continue
    return out


def load_feed(raw_path: Path, decoder_path: Path, outdir: Path):
    sys.path.insert(0, str(decoder_path.parent))
    import gen_g017_decoder as decoder
    from gen_g017_decoder import stream_length_prefixed_frames
    frame_rows, counters = [], Counter()
    with gzip.open(raw_path, "rb") as f:
        for ix, frame in stream_length_prefixed_frames(f):
            digest = hashlib.sha256(frame).hexdigest()
            decoded = decoder.decode_single_frame(frame, ix)
            counters["frames"] += 1
            counters[f"status_{decoded.decode_status}"] += 1
            if decoded.frame_type == "NITRO_JSON":
                for m in decoded.messages:
                    counters["kind_messages"] += sum(m.kind_counts.values())
                    counters["unsupported_kind_messages"] += sum(m.unsupported_kinds.values())
                    if m.decode_error:
                        counters["nested_decode_errors"] += 1
            txs = extract_raw_transactions(frame, decoder) if decoded.frame_type == "NITRO_JSON" else []
            counters["raw_tx_occurrences"] += len(txs)
            frame_rows.append({"frame_index": ix, "frame_sha256": digest, "decode_status": decoded.decode_status,
                               "frame_type": decoded.frame_type, "tx_count": len(txs), "transactions": txs})
    # Join frame SHA to the independent summary clock index; never infer block from sequence.
    summary = {}
    with (raw_path.parents[0].parent / "feed_summary.jsonl").open() as f:
        for line in f:
            try:
                d = json.loads(line); summary[d.get("frame_sha256")] = d
            except Exception:
                counters["bad_summary_lines"] += 1
    seen = set(); tx_index = []
    for fr in frame_rows:
        sm = summary.get(fr["frame_sha256"])
        if sm is None:
            counters["frame_missing_summary"] += 1
            continue
        seq = sm.get("sequence")
        for t in fr["transactions"]:
            if t["seq"] != seq:
                counters["raw_summary_sequence_mismatch"] += 1
                continue
            key = t["tx_hash"].lower()
            if key in seen:
                counters["duplicate_txhash_occurrences"] += 1
                continue
            seen.add(key)
            tx_index.append({**t, "seq": seq, "frame_sha256": fr["frame_sha256"],
                             "arrival_monotonic_ns": sm.get("first_arrival_monotonic_ns"),
                             "arrival_wall_ms": sm.get("first_arrival_wall_ms")})
    counters["unique_raw_txhashes"] = len(tx_index)
    (outdir / "raw_frame_index.jsonl").write_text("".join(json.dumps(x, separators=(",", ":"))+"\n" for x in frame_rows))
    (outdir / "feed_tx_index.jsonl").write_text("".join(json.dumps(x, separators=(",", ":"))+"\n" for x in tx_index))
    return tx_index, counters


def rpc_call(payload, attempt_no):
    body = json.dumps(payload, separators=(",", ":")).encode()
    req = urllib.request.Request(ENDPOINT, data=body, headers={"Content-Type": "application/json", "User-Agent": "g018-readonly/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=25) as res:
            return res.status, res.read(), None
    except urllib.error.HTTPError as e:
        return e.code, e.read(), "http_error"
    except Exception as e:
        return 0, str(e).encode(), type(e).__name__


def validate_swap_log(log, lo: int, hi: int):
    """Return a normalized real Swap log, or None when required evidence is malformed."""
    if not isinstance(log, dict) or log.get("removed") is not False:
        return None
    required = ("address", "transactionHash", "blockHash", "blockNumber", "transactionIndex", "logIndex", "topics", "data")
    if any(log.get(k) is None for k in required):
        return None
    try:
        address = log["address"].lower()
        txhash = log["transactionHash"].lower()
        blockhash = log["blockHash"].lower()
        if len(address) != 42 or not address.startswith("0x") or len(txhash) != 66 or len(blockhash) != 66:
            return None
        int(address[2:],16); int(txhash[2:],16); int(blockhash[2:],16)
        block = int(log["blockNumber"],16)
        txi = int(log["transactionIndex"],16); logi = int(log["logIndex"],16)
        topics = log["topics"]
        if not isinstance(topics,list) or any(not isinstance(t,str) or len(t)!=66 or not t.startswith("0x") for t in topics):
            return None
        kind = next((k for k,v in TOPICS.items() if v == topics[0].lower()), None) if topics else None
        if kind is None or not lo <= block <= hi:
            return None
        expected_data_bytes = {"V2":128,"V3":160,"V4":192}[kind]
        if len(log["data"]) != 2 + expected_data_bytes*2 or not log["data"].startswith("0x"):
            return None
        if kind in ("V2","V3") and len(topics)!=3:
            return None
        if kind == "V4" and (address != V4_MANAGER or len(topics)!=3):
            return None
        return {**log,"kind":kind,"blockNumberInt":block,"transactionIndexInt":txi,"logIndexInt":logi}
    except (TypeError, ValueError, IndexError):
        return None


def pool_key(log):
    if log["kind"] == "V4":
        return ("V4", log["address"].lower(), log["topics"][1].lower() if len(log["topics"]) > 1 else None)
    return (log["kind"], log["address"].lower())


def collect_logs(outdir: Path, max_attempts=600):
    rpcdir = outdir / "rpc_raw"; rpcdir.mkdir(parents=True, exist_ok=True)
    raw_path = rpcdir / "getlogs_responses.jsonl"
    ledger_path = outdir / "coverage_ledger.jsonl"
    spans = [(b, min(b + 999, END)) for b in range(START, END + 1, 1000)]
    ledger, logs, attempts, last_at = [], [], 0, 0.0
    for lo, hi in spans:
        payload = {"jsonrpc":"2.0","id":attempts+1,"method":"eth_getLogs","params":[{"fromBlock":hex(lo),"toBlock":hex(hi),"topics":[list(TOPICS.values())]}]}
        done = False; range_error = None
        for retry in range(3):
            if attempts >= max_attempts: break
            wait = max(0.0, 1.0 - (time.monotonic() - last_at))
            if wait: time.sleep(wait)
            last_at = time.monotonic(); attempts += 1
            attempted_utc = datetime.now(timezone.utc).isoformat()
            status, body, error = rpc_call(payload, attempts)
            range_error = error
            # Store exactly the provider body and a credential-free request envelope.
            response_digest = hashlib.sha256(body).hexdigest()
            try:
                raw_body = body.decode("utf-8")
                body_encoding = "utf-8"
            except UnicodeDecodeError:
                raw_body = base64.b64encode(body).decode("ascii")
                body_encoding = "base64"
            row = {"attempt":attempts,"attempted_utc":attempted_utc,"range":[lo,hi],"retry":retry,"http_status":status,"error":error,
                   "request":{"method":"eth_getLogs","params":[{"fromBlock":hex(lo),"toBlock":hex(hi),"topics":[list(TOPICS.values())]}]},
                   "response_body_sha256":response_digest,
                   "response_body_encoding":body_encoding,"response_body":raw_body}
            with raw_path.open("a") as f: f.write(json.dumps(row,separators=(",",":"))+"\n")
            try: doc = json.loads(body)
            except Exception: doc = None
            if status == 200 and isinstance(doc,dict) and "result" in doc and isinstance(doc["result"],list):
                items=doc["result"]
                valid=[normalized for x in items if (normalized:=validate_swap_log(x,lo,hi)) is not None]
                logs.extend(valid)
                ledger.append({"from":lo,"to":hi,"status":"completed","provider_log_count":len(items),"validated_swap_logs":len(valid),"attempts":retry+1})
                done=True; break
            if status == 429:
                range_error = "rate_limited_retries_exhausted"
                if retry < 2: time.sleep(30)
            elif 400 <= status < 500:
                range_error = error or f"http_{status}"
                break
            elif retry < 2:
                time.sleep(min(2**retry, 4))
            else:
                range_error = error or f"http_{status}"
        if not done:
            ledger.append({"from":lo,"to":hi,"status":"error_or_partial","attempts":min(retry+1,3),"error":range_error or "attempt_limit"})
            if attempts >= max_attempts: break
    ledger_path.write_text("".join(json.dumps(x,separators=(",",":"))+"\n" for x in ledger))
    # Deduplicate provider duplicates by the canonical log tuple.
    uniq={}
    for x in logs:
        uniq[(x["transactionHash"].lower(),x["logIndex"].lower(),x["blockHash"].lower())]=x
    logs=list(uniq.values())
    (outdir/"validated_swap_logs.jsonl").write_text("".join(json.dumps(x,separators=(",",":"))+"\n" for x in logs))
    return logs, {"http_attempts":attempts,"ranges_total":len(spans),"ranges_completed":sum(x["status"]=="completed" for x in ledger),"ranges_failed":sum(x["status"]!="completed" for x in ledger),"logs_validated":len(logs)}


def percentile(values, p):
    if not values: return None
    a=sorted(values); return a[min(len(a)-1, max(0, int((len(a)-1)*p+0.5)))]


def analyze(tx_index, logs, outdir: Path):
    txs={t["tx_hash"].lower():t for t in tx_index}
    logs_by_pool=defaultdict(list); joins=[]; counts=Counter()
    for lg in logs:
        t=txs.get(lg["transactionHash"].lower())
        if t is None: counts["unjoined_logs"]+=1; continue
        counts["joined_logs"]+=1
        block=int(lg["blockNumber"],16)
        if not START <= block <= END: counts["joined_logs_out_of_candidate_block_range"]+=1
        pool=pool_key(lg)
        if pool[-1] is None: counts["v4_missing_poolid"]+=1; continue
        e={"seq":t["seq"],"tx_hash":t["tx_hash"],"sender":t["sender"],"pool":pool,"block":block,"txi":int(lg["transactionIndex"],16),"logi":int(lg["logIndex"],16),"frame_sha256":t["frame_sha256"],"arrival_ns":t["arrival_monotonic_ns"]}
        joins.append(e); logs_by_pool[pool].append(e)
    # Collapse multiple Swap logs for a tx/pool to one observed event.
    events=[]; event_seen=set()
    for e in sorted(joins,key=lambda z:(z["block"],z["txi"],z["logi"])):
        key=(e["pool"],e["tx_hash"])
        if key not in event_seen: events.append(e); event_seen.add(key)
    events_by_pool=defaultdict(list)
    for e in events: events_by_pool[e["pool"]].append(e)
    pairs=[]; adjacent_pairs=[]; excluded_by_sender=defaultdict(Counter)
    for pool, seqevents in events_by_pool.items():
        for trigger, candidate in zip(seqevents, seqevents[1:]):
            dq=candidate["seq"]-trigger["seq"] if candidate["seq"] is not None and trigger["seq"] is not None else None
            same_frame=candidate["frame_sha256"]==trigger["frame_sha256"]
            dt=None
            if not same_frame and candidate["arrival_ns"] is not None and trigger["arrival_ns"] is not None:
                dt=(candidate["arrival_ns"]-trigger["arrival_ns"])/1e6
            adjacent_pairs.append({"pool":pool,"trigger_tx":trigger["tx_hash"],"trigger_sender":trigger["sender"],"next_tx":candidate["tx_hash"],"next_sender":candidate["sender"],"delta_seq":dq,"delta_ms":dt,"same_block":candidate["block"]==trigger["block"],"same_frame_censored":same_frame,"trigger_block":trigger["block"],"next_block":candidate["block"],"trigger_frame":trigger["frame_sha256"],"next_frame":candidate["frame_sha256"]})
        for i,trigger in enumerate(seqevents):
            for candidate in seqevents[i+1:]:
                dq=candidate["seq"]-trigger["seq"] if candidate["seq"] is not None and trigger["seq"] is not None else None
                if dq is None: counts["missing_seq_order"]+=1; excluded_by_sender[candidate["sender"]]["missing_seq_order"]+=1; continue
                if dq<0: counts["negative_seq_order"]+=1; excluded_by_sender[candidate["sender"]]["negative_seq_order"]+=1; continue
                if dq==0 and candidate["frame_sha256"] != trigger["frame_sha256"]:
                    counts["equal_seq_cross_frame_order"]+=1; excluded_by_sender[candidate["sender"]]["equal_seq_cross_frame_order"]+=1; continue
                if dq>20: continue
                if candidate["tx_hash"]==trigger["tx_hash"] or candidate["sender"]==trigger["sender"]:
                    counts["self_or_same_sender"]+=1; excluded_by_sender[candidate["sender"]]["self_or_same_sender"]+=1; continue
                dt=None
                same_frame = candidate["frame_sha256"] == trigger["frame_sha256"]
                if same_frame:
                    counts["same_frame_censored_pairs"]+=1
                elif candidate["arrival_ns"] is None or trigger["arrival_ns"] is None:
                    counts["missing_clock_pairs"]+=1; excluded_by_sender[candidate["sender"]]["missing_clock_pairs"]+=1
                else:
                    dt=(candidate["arrival_ns"]-trigger["arrival_ns"])/1e6
                    if dt<0:
                        counts["negative_clock_pairs"]+=1; excluded_by_sender[candidate["sender"]]["negative_clock_pairs"]+=1; continue
                pairs.append({"pool":pool,"trigger_tx":trigger["tx_hash"],"trigger_sender":trigger["sender"],"bot_tx":candidate["tx_hash"],"bot_sender":candidate["sender"],"delta_seq":dq,"delta_ms":dt,"same_block":candidate["block"]==trigger["block"],"trigger_block":trigger["block"],"bot_block":candidate["block"],"trigger_frame":trigger["frame_sha256"],"bot_frame":candidate["frame_sha256"]})
    # Only recurring distinct successful swap tx addresses (>=3) count as candidates.
    by_sender=defaultdict(list)
    for p in pairs: by_sender[p["bot_sender"]].append(p)
    bots=[]
    for sender, ps in by_sender.items():
        ntx=len({p["bot_tx"] for p in ps})
        if ntx<3: continue
        ds=[p["delta_seq"] for p in ps]; dts=[p["delta_ms"] for p in ps if p["delta_ms"] is not None]
        buckets=Counter("<50ms" if x<50 else "50-250ms" if x<250 else "250-1000ms" if x<=1000 else ">1000ms" for x in dts)
        bots.append({"sender":sender,"unique_bot_txs":ntx,"pairs":len(ps),"delta_seq_p50":percentile(ds,.5),"delta_seq_p90":percentile(ds,.9),"cross_frame_delta_ms_p50":percentile(dts,.5),"cross_frame_delta_ms_p90":percentile(dts,.9),"same_block_ratio":sum(p["same_block"] for p in ps)/len(ps),"latency_buckets":dict(buckets),"same_frame_censored_pairs":sum(p["trigger_frame"]==p["bot_frame"] for p in ps),"missing_clock_pairs":sum(p["delta_ms"] is None and p["trigger_frame"]!=p["bot_frame"] for p in ps),"negative_receive_clock_pairs":excluded_by_sender[sender].get("negative_clock_pairs",0),"negative_seq_order_pairs":excluded_by_sender[sender].get("negative_seq_order",0),"unsupported_kind_tx_count":None,"unsupported_kind_sender_attribution":"UNKNOWN; global unsupported messages are not attributable to sender","excluded_counts":dict(excluded_by_sender[sender]),"pairs_sample":ps[:2],"causal_reaction":"UNKNOWN"})
    (outdir/"candidate_pairs.jsonl").write_text("".join(json.dumps(x,separators=(",",":"))+"\n" for x in pairs))
    (outdir/"all_adjacent_pairs.jsonl").write_text("".join(json.dumps(x,separators=(",",":"))+"\n" for x in adjacent_pairs))
    recurring_senders={b["sender"] for b in bots}
    result={"schema":"g018-swap-log-reaction-v1","candidate_block_range":{"start":START,"end":END,"mapping":"candidate query bounds only; successful log blockNumber is execution evidence"},"counts":dict(counts),"unique_txhash_joined":len({e["tx_hash"] for e in joins}),"joined_log_events":len(joins),"dedup_pool_tx_events":len(events),"all_adjacent_swap_pairs":len(adjacent_pairs),"all_adjacent_same_sender_pairs":sum(p["trigger_sender"]==p["next_sender"] for p in adjacent_pairs),"window_candidate_pairs":len(pairs),"recurring_bot_candidate_pairs":sum(p["bot_sender"] in recurring_senders for p in pairs),"candidate_pair_same_block_ratio":(sum(p["same_block"] for p in pairs)/len(pairs) if pairs else None),"recurring_bot_candidates":bots,"bot_candidate_count":len(bots),"causal_attribution":"UNKNOWN; recurring same-pool temporal co-occurrence only"}
    (outdir/"analysis_result.json").write_text(json.dumps(result,indent=2)+"\n")
    return result


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--data",type=Path,required=True); ap.add_argument("--out",type=Path,required=True)
    ap.add_argument("--decoder",type=Path)
    ap.add_argument("--collect",action="store_true"); ap.add_argument("--max-attempts",type=int,default=600)
    ap.add_argument("--reanalyze-existing",action="store_true")
    ap.add_argument("--collect-only",action="store_true")
    args=ap.parse_args(); args.out.mkdir(parents=True,exist_ok=True)
    if args.collect_only:
        logs, counts=collect_logs(args.out,args.max_attempts)
        (args.out/"collection_counts.json").write_text(json.dumps(counts,indent=2)+"\n")
        print(json.dumps(counts,sort_keys=True))
        return
    if args.reanalyze_existing:
        prior=json.loads((args.out/"analysis_result.json").read_text())
        tx_index=[json.loads(x) for x in (args.out/"feed_tx_index.jsonl").open()]
        all_logs=[json.loads(x) for x in (args.out/"validated_swap_logs.jsonl").open()]
        logs=[z for x in all_logs if (z:=validate_swap_log(x,START,END)) is not None]
        r=analyze(tx_index,logs,args.out)
        ledger=[json.loads(x) for x in (args.out/"coverage_ledger.jsonl").open()]
        attempts=[json.loads(x) for x in (args.out/"rpc_raw/getlogs_responses.jsonl").open()]
        r["feed_counts"]=prior.get("feed_counts",{})
        r["collection_counts"]={"http_attempts":len(attempts),"ranges_total":len(ledger),"ranges_completed":sum(x["status"]=="completed" for x in ledger),"ranges_failed":sum(x["status"]!="completed" for x in ledger),"logs_validated":len(logs),"strict_logs_dropped":len(all_logs)-len(logs)}
        (args.out/"analysis_result.json").write_text(json.dumps(r,indent=2)+"\n")
        print(json.dumps({"counts":r["counts"],"joined_tx":r["unique_txhash_joined"],"joined_logs":r["joined_log_events"],"same_block_ratio":r["candidate_pair_same_block_ratio"],"bot_candidate_count":r["bot_candidate_count"],"collection_counts":r["collection_counts"]},sort_keys=True))
        return
    if args.decoder is None:
        ap.error("--decoder is required unless --reanalyze-existing is used")
    tx_index,feed_counts=load_feed(args.data/"feed_raw/feed_20261009_21.raw.gz",args.decoder,args.out)
    logs,collect_counts=collect_logs(args.out,args.max_attempts) if args.collect else ([],{"skipped":True})
    result=analyze(tx_index,logs,args.out)
    result["feed_counts"]=dict(feed_counts); result["collection_counts"]=collect_counts
    (args.out/"analysis_result.json").write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps({"feed_counts":dict(feed_counts),"collection_counts":collect_counts,"joins":result["counts"],"bot_candidates":result["bot_candidate_count"]},sort_keys=True))

if __name__=="__main__": main()
