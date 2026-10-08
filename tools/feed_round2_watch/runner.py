#!/usr/bin/env python3
"""Bounded T006 Mac-side watcher. Never runs unless explicitly invoked."""
from __future__ import annotations
import argparse, datetime as dt, hashlib, json, os, re, subprocess, sys, time
import gzip
import shutil
import statistics
from pathlib import Path

HERE = Path(__file__).resolve().parent
SNAPSHOT_TOOL = HERE.parent / "feed_round2_snapshot" / "snapshot_once.py"
ANALYZER = HERE.parent / "feed_round2_competition" / "analyze.py"
DEFAULT_DEADLINE = "2026-10-08T09:45:16+00:00"
MAX_RAW_BYTES = 10_000_000_000
MAX_FEED_SCAN_COMPRESSED = 1_000_000_000

def report_due(n, previous):
    return (n >= 10 and previous == 0) or (n >= 10 and n - previous >= 30)

def exact_feed_join(tx_hash, decoded_rows):
    """Only exact decoder-recovered transaction hashes can supply feed timestamps."""
    target=str(tx_hash or "").lower()
    return next((r for r in decoded_rows if str(r.get("tx_hash","")).lower()==target),None) if target else None

def should_stop(now, deadline, health, window_alive):
    if now >= deadline: return "deadline"
    if health is False: return "head_lag_or_health"
    if window_alive is False: return "window_exit"
    return None

def current_sent_hashes(snapshot_dir):
    """Use actual order_sent events from this window; old ledger is not an order source."""
    paths = [Path(snapshot_dir)/f"files/run/{stage}/{rel}" for stage in ("canary","window") for rel in ("state/events.jsonl","state/ctl_trace.jsonl","bridge_out/runner_orders.jsonl")]
    hashes = set()
    for path in paths:
        try: lines = path.open(encoding="utf-8", errors="replace")
        except OSError: continue
        with lines:
            for line in lines:
                try: row=json.loads(line)
                except ValueError: continue
                msg=row.get("message", row.get("msg", {}))
                if isinstance(msg,str):
                    try: msg=json.loads(msg)
                    except ValueError: msg={}
                x={**(msg if isinstance(msg,dict) else {}),**row}
                typ=x.get("event_type") or x.get("msg_type") or (msg.get("type") if isinstance(msg,dict) else x.get("type"))
                h=x.get("tx_hash")
                if (typ == "order_sent" or (path.name == "runner_orders.jsonl" and x.get("outcome")=="sent")) and isinstance(h,str) and len(h)==66 and h.startswith("0x"):
                    hashes.add(h.lower())
    return hashes

def ssh_snapshot(target, timeout, expected, orders):
    """One SSH stdin invocation, returning bounded stdout; no node file writes."""
    reader=(HERE.parent/"feed_round2_snapshot"/"remote_reader.py").read_text()
    # Capture process identity and P4 marker alongside the snapshot without opening sockets.
    orders_b64=__import__('base64').b64encode(json.dumps(orders,separators=(',',':')).encode()).decode()
    body = "import json,pathlib,time\n" + \
      f"p=pathlib.Path('/proc'); state={{'type':'watch_process_state','wall_ns':time.time_ns(),'mono_ns':time.monotonic_ns(),'expected':{{}}}}\n" + \
      f"for pid,start in {expected!r}.items():\n try:\n  stat=(p/str(pid)/'stat').read_text().rsplit(')',1)[1].split(); state['expected'][str(pid)]={{'starttime':int(stat[19]),'matches':int(stat[19])==start and stat[0]!='Z'}}\n except (OSError,ValueError,IndexError): state['expected'][str(pid)]={{'matches':False}}\n" + \
      "health=pathlib.Path('/home/ubuntu/rhlive/run/window/state/events.jsonl'); state['head_lag_ms']=None\ntry:\n lines=health.read_bytes()[-262144:].splitlines()\n for line in reversed(lines):\n  try:\n   x=json.loads(line); v=x.get('head_lag_ms'); factor=1\n   if v is None: v=x.get('head_lag_s'); factor=1000\n   if v is not None: state['head_lag_ms']=float(v)*factor; break\n  except (ValueError,TypeError): pass\nexcept OSError: pass\n" + \
      "print(json.dumps(state,separators=(',',':')),flush=True)\n" + reader.replace('if __name__ == "__main__":\n    main()', 'main()') + \
      "\n# T006 explicit read-only per-new-order RPC, node loopback only\nimport base64,urllib.request\n_orders=json.loads(base64.b64decode('"+orders_b64+"'))\n_allowed={'eth_getTransactionReceipt','eth_getBlockByNumber','eth_getTransactionByHash','eth_getLogs'}\n_sw=['0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822','0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67','0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f','0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83']\n_last=0.;_calls=0;_order_hash=None\ndef _rpc(m,p):\n global _last,_calls,_order_hash\n assert m in _allowed\n time.sleep(max(0,1/9-(time.monotonic()-_last)))\n req=urllib.request.Request('http://127.0.0.1:8547',data=json.dumps({'jsonrpc':'2.0','id':_calls+1,'method':m,'params':p}).encode(),headers={'Content-Type':'application/json'})\n _last=time.monotonic();_calls+=1\n try:\n  with urllib.request.urlopen(req,timeout=8) as r:a=json.load(r)\n  result=a.get('result')\n  if m=='eth_getBlockByNumber' and isinstance(result,dict):\n   result={k:result.get(k) for k in ('number','hash','timestamp')}; result['transactions']=[{k:t.get(k) for k in ('hash','type','transactionIndex','from','to','input')} for t in a.get('result',{}).get('transactions',[]) if isinstance(t,dict)]\n  elif m=='eth_getTransactionByHash' and isinstance(result,dict):result={k:result.get(k) for k in ('hash','blockNumber','transactionIndex','from','to','input')}\n  o={'type':'node_rpc_record','order_tx_hash':_order_hash,'call':_calls,'method':m,'params':p,'result':result,'error':a.get('error')}\n except Exception as e:o={'type':'node_rpc_record','order_tx_hash':_order_hash,'call':_calls,'method':m,'params':p,'error_type':type(e).__name__,'error':str(e)[:500]}\n print(json.dumps(o,separators=(',',':')),flush=True);return o.get('result')\nfor _o in _orders:\n h=_o['hash'];_order_hash=h; qb=int(_o['qb'],16) if isinstance(_o.get('qb'),str) else int(_o.get('qb') or 0)\n try:\n  rc=_rpc('eth_getTransactionReceipt',[h]); tx=_rpc('eth_getTransactionByHash',[h])\n  if not isinstance(rc,dict) or not rc.get('blockNumber') or not isinstance(tx,dict):continue\n  landing=int(rc['blockNumber'],16); hi=min(landing,qb+31); nums=list(range(qb,hi+1)) if hi>=qb else []\n  if landing not in nums:nums.append(landing)\n  raw=tx.get('input','0x'); data=raw[2:] if isinstance(raw,str) else ''; wl=json.load(open('/home/ubuntu/rhlive/inputs/rh_signer_limits.window.json')); allow={str(x).lower() for x in wl.get('allowed_pools',[])}\n  cand=set()\n  try:\n   if data[:8].lower()=='38c73b70':\n    ab=bytes.fromhex(data[8:]); off=int.from_bytes(ab[32:64],'big'); n=int.from_bytes(ab[off:off+32],'big')\n    if n<=32 and off+32+n*192<=len(ab):\n     for j in range(n):\n      q=off+32+j*192; kind=int.from_bytes(ab[q:q+32],'big')\n      if kind in (1,2):cand.add('0x'+ab[q+44:q+64].hex())\n      elif kind==3:cand.add('0x'+ab[q+64:q+96].hex())\n  except (ValueError,IndexError):pass\n  mine=sorted(cand & allow); addrs=[x for x in mine if len(x)==42]; ids=[x for x in mine if len(x)==66]\n  for bn in nums:\n   _rpc('eth_getBlockByNumber',[hex(bn),True])\n   if addrs:_rpc('eth_getLogs',[{'fromBlock':hex(bn),'toBlock':hex(bn),'address':addrs,'topics':[_sw[0:2]+[_sw[3]]]}])\n   if ids:_rpc('eth_getLogs',[{'fromBlock':hex(bn),'toBlock':hex(bn),'address':'0x8366a39cc670b4001a1121b8f6a443a643e40951','topics':[[_sw[2]],ids]}])\n  print(json.dumps({'type':'node_rpc_coverage','order_tx_hash':h,'quote_block':qb,'landing_block':landing,'queried_blocks':nums,'coverage_watermark':max(nums) if nums else None,'coverage_status':'REQUESTED_CALLS_RECORDED','clipped':landing>qb+31,'own_pool_candidates':mine,'calls':_calls,'max_rps':9},separators=(',',':')),flush=True)\n except Exception as e: print(json.dumps({'type':'node_rpc_coverage','order_tx_hash':h,'error_type':type(e).__name__,'error':str(e)[:500],'calls':_calls},separators=(',',':')),flush=True)\n"
    proc=subprocess.run(["ssh", "-i", os.path.expanduser("~/.ssh/aws-rh.pem"), "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "ubuntu@18.191.158.48", "nice -n 19 python3 -"],input=body,text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout)
    if proc.returncode: raise RuntimeError(f"ssh_exit={proc.returncode}: {proc.stderr[-2000:]}")
    if len((proc.stdout+proc.stderr).encode()) > 300*1024*1024: raise RuntimeError("snapshot SSH output exceeded 300 MiB safety cap")
    return proc.stdout,len((proc.stdout+proc.stderr).encode())

def ssh_poll(timeout, expected):
    body="""import json,pathlib,time
p=pathlib.Path('/proc'); s={'type':'poll','wall_ns':time.time_ns(),'mono_ns':time.monotonic_ns(),'expected':{},'orders':[],'errors':[],'head_lag_ms':None}
for pid,start in EXPECTED.items():
 try:a=(p/str(pid)/'stat').read_text().rsplit(')',1)[1].split();s['expected'][str(pid)]={'matches':int(a[19])==start and a[0]!='Z','starttime':int(a[19])}
 except (OSError,ValueError,IndexError):s['expected'][str(pid)]={'matches':False}
for stage in ('canary','window'):
 f=pathlib.Path('/home/ubuntu/rhlive/run')/stage/'state/events.jsonl'
 try:
  with f.open('rb') as h:h.seek(max(0,f.stat().st_size-8*1024*1024)); lines=h.read().splitlines()
  for ln in lines:
   try:x=json.loads(ln)
   except ValueError:continue
   m=x.get('message',x.get('msg',{}))
   if isinstance(m,str):
    try:m=json.loads(m)
    except ValueError:m={}
   z={**(m if isinstance(m,dict) else {}),**x}; typ=z.get('event_type') or z.get('msg_type') or (m.get('type') if isinstance(m,dict) else z.get('type'))
   lag=z.get('head_lag_ms')
   if lag is not None:
    try:s['head_lag_ms']=max(float(lag),s['head_lag_ms'] or 0)
    except (ValueError,TypeError):pass
   elif z.get('head_lag_s') is not None:
    try:s['head_lag_ms']=max(1000*float(z.get('head_lag_s')),s['head_lag_ms'] or 0)
    except (ValueError,TypeError):pass
   hh=z.get('tx_hash')
   if typ=='order_sent' and isinstance(hh,str) and len(hh)==66 and hh.startswith('0x'):
    qb=z.get('quote_block',z.get('head_block_at_send'));s['orders'].append({'stage':stage,'hash':hh.lower(),'qb':qb})
 except OSError as e:s['errors'].append({'path':str(f),'type':type(e).__name__,'message':str(e)[:300]})
 # ctl_trace is independently sampled so order_sent is not lost when events rotate.
 f=pathlib.Path('/home/ubuntu/rhlive/run')/stage/'state/ctl_trace.jsonl'
 try:
  with f.open('rb') as h:h.seek(max(0,f.stat().st_size-8*1024*1024)); lines=h.read().splitlines()
  for ln in lines:
   try:x=json.loads(ln)
   except ValueError:continue
   m=x.get('message',x.get('msg',{}))
   if isinstance(m,str):
    try:m=json.loads(m)
    except ValueError:m={}
   z={**(m if isinstance(m,dict) else {}),**x};typ=z.get('event_type') or z.get('msg_type') or (m.get('type') if isinstance(m,dict) else z.get('type'));hh=z.get('tx_hash')
   if typ=='order_sent' and isinstance(hh,str) and len(hh)==66 and hh.startswith('0x'):
    qb=z.get('quote_block',z.get('head_block_at_send'));s['orders'].append({'stage':stage,'hash':hh.lower(),'qb':qb})
 except OSError as e:s['errors'].append({'path':str(f),'type':type(e).__name__,'message':str(e)[:300]})
print(json.dumps(s,separators=(',',':')),flush=True)
""".replace("EXPECTED",repr(expected))
    proc=subprocess.Popen(["ssh","-i",os.path.expanduser("~/.ssh/aws-rh.pem"),"-o","BatchMode=yes","-o","ConnectTimeout=8","ubuntu@18.191.158.48","nice -n 19 python3 -"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    try: stdout,stderr=proc.communicate(input=body,timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill();proc.communicate();raise TimeoutError("ssh_poll_timeout")
    if proc.returncode:raise RuntimeError(f"ssh_poll_exit={proc.returncode}: {stderr[-1500:]}")
    result=json.loads(stdout.splitlines()[-1]);result["_raw_bytes"]=len((stdout+stderr).encode());result["_ssh_pid"]=proc.pid
    return result

def index_feed(capture_dir, output, needed_blocks=None, node_output=None, max_compressed=MAX_FEED_SCAN_COMPRESSED):
    """Stream-decode gzip captures with stage0decoder; never infer hashes from raw text."""
    capture_dir=Path(capture_dir)
    files=sorted(capture_dir.glob("*.jsonl.gz"))
    total=sum(p.stat().st_size for p in files)
    if total>max_compressed: raise ValueError(f"feed scan budget exceeded: {total} compressed bytes")
    sys.path.insert(0,str(HERE.parent))
    from feed_stage0_decoder import FeedStage0Decoder
    output=Path(output); output.parent.mkdir(parents=True,exist_ok=True)
    known=set()
    if output.exists():
        with output.open(encoding="utf-8") as f:
            for line in f:
                try: row=json.loads(line); known.add((row.get("feed_seq"),row.get("encounter_ordinal")))
                except ValueError: pass
    added=0; node_added=0; errors=[]; needed=set(needed_blocks or [])
    node_output=Path(node_output) if node_output else output.with_name("node_ws_evidence.jsonl")
    node_output.parent.mkdir(parents=True,exist_ok=True)
    node_known=set()
    if node_output.exists():
        with node_output.open(encoding="utf-8") as f:
            for line in f:
                try:r=json.loads(line);node_known.add((r.get("kind"),r.get("block_number"),r.get("transactionHash"),r.get("logIndex")))
                except ValueError:pass
    with output.open("a",encoding="utf-8") as out:
        for path in files:
            try:
                with gzip.open(path,"rt",encoding="utf-8",errors="replace") as f:
                    for line_no,line in enumerate(f,1):
                        try: envelope=json.loads(line)
                        except ValueError: continue
                        if envelope.get("kind") in ("head","logs"):
                            kind=envelope.get("kind"); raw_item={}
                            try: raw_item=json.loads(envelope.get("raw","{}"))
                            except (ValueError,TypeError):pass
                            sub=raw_item.get("params",{}).get("result",{}) if isinstance(raw_item,dict) else {}
                            block=as_num(envelope.get("block_number",envelope.get("block")))
                            if block is None and isinstance(sub,dict):block=as_num(sub.get("blockNumber",sub.get("number")))
                            if needed and block not in needed:continue
                            if kind=="logs" and isinstance(sub,dict):
                                row={"kind":"node_ws_log_arrival","record":"node_ws_log_arrival","blockNumber":block,"transactionHash":sub.get("transactionHash"),"transactionIndex":sub.get("transactionIndex"),"logIndex":sub.get("logIndex"),"address":sub.get("address"),"topics":sub.get("topics"),"mono_ns":envelope.get("mono_ns"),"recv_ns":envelope.get("mono_ns"),"wall_ns":envelope.get("wall_ns"),"source_path":str(path)}
                            elif kind=="head":row={"kind":"node_new_head_arrival","block_number":block,"hash":sub.get("hash") if isinstance(sub,dict) else None,"mono_ns":envelope.get("mono_ns"),"wall_ns":envelope.get("wall_ns"),"source_path":str(path)}
                            else:row=None
                            if row:
                                key=(row["kind"],row.get("block_number",row.get("blockNumber")),row.get("transactionHash"),row.get("logIndex"))
                                if key not in node_known:
                                    with node_output.open("a",encoding="utf-8") as nf:nf.write(json.dumps(row,separators=(",",":"))+"\n")
                                    node_known.add(key);node_added+=1
                            continue
                        if envelope.get("kind")!="feed" or not isinstance(envelope.get("raw"),str): continue
                        seq=envelope.get("seq")
                        if needed and seq not in needed:continue
                        try: raw_doc=json.loads(envelope["raw"])
                        except ValueError: continue
                        header=None
                        try: header=raw_doc["messages"][0]["message"]["message"]["header"]
                        except (KeyError,IndexError,TypeError): pass
                        l1_block=header.get("blockNumber") if isinstance(header,dict) else None
                        result=FeedStage0Decoder.decode_frame_line(envelope["raw"],line_no)
                        if result.status!="OK": continue
                        seq=envelope.get("seq",result.sequence_number);block=seq
                        for tx in result.transactions:
                            key=(tx.sequence_number,tx.encounter_ordinal)
                            if key in known: continue
                            row={"kind":"feed_tx","feed_seq":tx.sequence_number,"block_number":tx.sequence_number,"l1_block_number":l1_block,
                                 "mono_ns":envelope.get("mono_ns"),"wall_ns":envelope.get("wall_ns"),
                                 "frame_index":line_no,"transaction_count":len(result.transactions),**tx.to_dict(),
                                 "source_path":str(path)}
                            out.write(json.dumps(row,separators=(",",":"))+"\n");known.add(key);added+=1
            except (OSError,EOFError) as exc:
                errors.append({"path":str(path),"error_type":type(exc).__name__,"message":str(exc)[:300]})
    return {"files":len(files),"compressed_bytes_scanned":total,"transactions_added":added,"node_rows_added":node_added,"index_path":str(output),"node_index_path":str(node_output),"needed_blocks":sorted(needed),"errors":errors}

def as_num(value):
    try:return int(value,16) if isinstance(value,str) and value.startswith("0x") else int(value) if value is not None else None
    except (ValueError,TypeError):return None

def _show(value):
            return "UNKNOWN" if value is None else str(value)

FIXED_FIRST10_MARKER = "<!-- T006_FIXED_FIRST10 -->"

def report_output_paths(artifacts_root):
    """Choose cumulative destinations once a human-marked fixed first report exists."""
    artifacts=Path(artifacts_root)
    primary_compete=artifacts/"ops/rusthot/P4_ROUND2_COMPETITION_CN.md"
    primary_report=artifacts/"ops/t2/feed/REPORT-T006.md"
    protected=False
    for path in (primary_compete,primary_report):
        try:
            if FIXED_FIRST10_MARKER in path.read_text(encoding="utf-8"):
                protected=True;break
        except OSError:pass
    if protected:
        return (artifacts/"ops/rusthot/P4_ROUND2_COMPETITION_CUMULATIVE_CN.md",
                artifacts/"ops/t2/feed/T006-logs/REPORT-T006-CUMULATIVE.md")
    return primary_compete,primary_report

def mark_final_reports(artifacts_root, body):
    """Write final report content without replacing a marked fixed first-ten report."""
    compete,report=report_output_paths(artifacts_root)
    compete.parent.mkdir(parents=True,exist_ok=True);report.parent.mkdir(parents=True,exist_ok=True)
    compete.write_text(body,encoding="utf-8");report.write_text(body,encoding="utf-8")
    return {"competition_report":str(compete),"task_report":str(report)}

def write_competition_report(snapshot, artifacts_root, actual_count, stop_reason="running", sent_hashes=None):
    """Run the canonical analyzer and render only fields actually present in its JSON."""
    snapshot=Path(snapshot); artifacts=Path(artifacts_root)
    analysis=snapshot.parent/(snapshot.name+"-analysis.json")
    proc=subprocess.run([sys.executable,str(ANALYZER),str(snapshot),"--out",str(analysis)],capture_output=True,text=True,timeout=120)
    if proc.returncode: raise RuntimeError("competition_analyzer: "+proc.stderr[-1500:])
    payload=json.loads(analysis.read_text(encoding="utf-8")); rows=payload.get("orders",[])
    hashes={str(r.get("tx_hash","")).lower() for r in rows if r.get("tx_hash")}; expected={str(x).lower() for x in (sent_hashes or [])}
    reconciled=(hashes==expected)
    complete=(actual_count>=10 and len(rows)>=10 and reconciled)
    label="[DONE] T-006" if complete else "[BLOCKED] T-006 DEGENERATE or analyzer order coverage mismatch"
    lines=[label,"","第二轮逐单竞争分析（自动生成；缺失字段保留 UNKNOWN）。",f"本轮实际去重 order_sent 数：{actual_count}；analyzer订单行：{len(rows)}；精确hash对账：{reconciled}；停止原因：{stop_reason}。",f"分析输入：{snapshot}",f"分析证据：{analysis}","时间口径：同一节点 CLOCK_MONOTONIC 用于 feed、8548 和 engine；绝对 UTC 仅采用各源 wall_ns 或 analyzer 标记的同机校准。仅 exact decoded tx hash 提供 feed 到达时间；缺失 feed 帧、包括采集缺口，保持 null，不用块时间补值。","","| 单 | 阶段 | ①→②→③→④→⑤ UTC | UTC来源 | ①→② / ②→③ / ③→④ / ④→⑤ ms | qb+N / 我方index/count | 触发index/count | single touch | pair touch | skip归因 | ArbExecuted gross raw | ArbSkipped guardIndex | evidence paths |", "|---|---|---|---|---|---|---|---|---|---|---:|---:|---|"]
    for r in rows:
        t=r.get("durations_ms",{}); landing=r.get("landing",{}); result=r.get("result",{}); oid=r.get("order_id") or r.get("tx_hash") or "UNKNOWN"
        utc=r.get("times_utc",{});absolute=" → ".join(_show(utc.get(k)) for k in ("feed_trigger","log_recv","eval_start","send_raw_returned","own_tx_feed"))
        utc_sources=json.dumps(r.get("times_utc_source") or {},ensure_ascii=False,separators=(",",":"))
        durations=" / ".join(_show(t.get(k)) for k in ("feed_to_log_ms","log_to_eval_ms","eval_to_send_ms","send_to_own_feed_ms"))
        place=f"{_show(landing.get('qb_plus_n'))} / {_show(landing.get('index_zero_based',landing.get('own_tx_feed_index')))} / {_show(landing.get('block_tx_count'))}"
        trigger_pos="UNKNOWN"
        trigger_hash=str(r.get("trigger_tx_hash") or "").lower()
        for bp in (snapshot/"rpc/blocks.jsonl",):
            try:
                with bp.open(encoding="utf-8") as bf:
                    for line in bf:
                        try:br=json.loads(line);bo=br.get("result",{});txs=bo.get("transactions",[])
                        except (ValueError,AttributeError):continue
                        hit=next((tx for tx in txs if str(tx.get("hash","")).lower()==trigger_hash),None)
                        if hit is not None:trigger_pos=f"{_show(hit.get('transactionIndex'))}/{len(txs)}";break
            except OSError:pass
        def competitors(key):
            xs=r.get(key)
            if not xs:return "UNKNOWN"
            if key=="competitors_single_pool_touch":return f"{len(xs)}笔单池触及；逐笔from/to/位置见分析JSON"
            return "; ".join(f"qb+{_show(x.get('qb_offset'))}:{_show(x.get('index'))}/{_show(x.get('block_count'))} {_show(x.get('from'))}→{_show(x.get('to'))} relblock={_show(x.get('relative_block_to_trigger'))}, relindex={_show(x.get('relative_to_trigger'))}" for x in xs)
        attr=r.get("skip_attribution") or {}
        skip=(attr.get("class") or "UNKNOWN")+"；事实="+str((attr.get("fact") or {}).get("evidence_label") or "UNKNOWN")+"；根因未证实"
        sources="; ".join(r.get("source_paths") or []) or "UNKNOWN"
        lines.append(f"| {oid} | {_show(r.get('stage'))} | {absolute} | {utc_sources} | {durations} | {place} | {trigger_pos} | {competitors('competitors_single_pool_touch')} | {competitors('competitors_same_pool_pair')} | {skip} | {_show(result.get('arb_executed_gross_raw'))} | {_show(result.get('arb_skipped_guard_index'))} | {sources} |")
    lines += ["","采集分段缺口：2026-10-08 03:45:17Z–03:56:56Z（go launcher正常退出后恢复真实window观测）；缺口内feed时刻UNKNOWN。窗口边界采用实际engine/bridge PID+starttime退出或09:45:16Z期限。", "Skip 归因保留 analyzer 输出；未知不按零，未执行或没有币价的数据不换算 USD。",f"逐单源路径见：{analysis}。"]
    available={k:[] for k in ("feed_to_log_ms","log_to_eval_ms","eval_to_send_ms","send_to_own_feed_ms")}
    for row in rows:
        for key in available:
            v=(row.get("durations_ms") or {}).get(key)
            if isinstance(v,(int,float)):available[key].append(v)
    medians={k:(statistics.median(v) if v else None) for k,v in available.items()}
    best=max((k for k,v in medians.items() if v is not None),key=lambda k:medians[k],default=None)
    next_step={"feed_to_log_ms":"优先测触发日志入口及feed直读的条件收益（Rust执行闸门仍未闭合）","log_to_eval_ms":"优先测块末评估排队","eval_to_send_ms":"优先拆分报价、签名和发送路径","send_to_own_feed_ms":"优先拆分发送通道与排序器入块等待；feed回传延迟尚混在本段"}.get(best,"UNKNOWN：没有实测分段")
    lines += ["",f"有值样本分段中位数(ms)：{json.dumps(medians,ensure_ascii=False)}。","下一步按本轮最大实测中位阶段优先："+next_step+"。这只是延迟改进方向，不构成 GO 或利润结论。"]
    text="\n".join(lines)+"\n"
    destinations=mark_final_reports(artifacts,text)
    return {"analysis":str(analysis),**destinations,"order_rows":len(rows),"label":label}

def attach_cumulative_rpc(snapshot, out_root):
    dest=Path(snapshot)/"rpc"
    dest.mkdir(exist_ok=True)
    prior=Path(out_root)/"rpc-cache"
    prior.mkdir(exist_ok=True)
    for name in ("receipts.jsonl","blocks.jsonl","trigger_logs.jsonl","node_rpc_raw.jsonl"):
        current=dest/name
        cache=prior/name
        if current.exists():
            with cache.open("ab") as out, current.open("rb") as inp:
                shutil.copyfileobj(inp,out)
        if cache.exists():shutil.copyfile(cache,current)


def attach_cumulative_feed(snapshot, out_root):
    files=Path(snapshot)/"files";files.mkdir(parents=True,exist_ok=True)
    for name in ("decoded_feed.jsonl","node_ws_evidence.jsonl"):
        src=Path(out_root)/name
        if src.is_file():shutil.copyfile(src,files/name)

def write_empty_blocked_report(artifacts_root, actual_count, stop_reason):
    artifacts=Path(artifacts_root); label=("[BLOCKED] T-006 DEGENERATE actual order_sent count below 10" if actual_count<10 else "[BLOCKED] T-006 analyzer evidence unavailable")
    body=(label+"\n\n"+f"实际去重 order_sent={actual_count}；停止原因={stop_reason}。\n"+
            "本轮没有可供逐单分析的完整快照；时间点、竞争位置、结果和 skip 原因均为 UNKNOWN。\n")
    mark_final_reports(artifacts,body)

def run(args):
    deadline=dt.datetime.fromisoformat(args.deadline).timestamp()
    out=Path(args.out_root); out.mkdir(parents=True,exist_ok=True)
    state_path=out/"state.json"
    state={"schema":"t006.watch-state.v1","started_utc":dt.datetime.now(dt.timezone.utc).isoformat(),"samples":[],"actual_sample_count":0,"sample_count":0,"child_pids":[],"raw_bytes":0,"orders_seen":[],"rpc_completed":[],"rpc_attempts":{}}
    if state_path.exists():
        try:
            prior=json.loads(state_path.read_text());state.update({k:prior[k] for k in ("samples","actual_sample_count","sample_count","child_pids","raw_bytes","orders_seen","rpc_completed","rpc_attempts","errors","last_report_order_count","last_snapshot") if k in prior})
        except (OSError,ValueError,TypeError): pass
    previous_report_n=int(state.get("last_report_order_count",0)); last_snapshot=Path(state["last_snapshot"]) if state.get("last_snapshot") and Path(state["last_snapshot"]).is_dir() else None; failures=0; stop_reason=""
    while True:
        reason=should_stop(time.time(),deadline,None if failures<2 else False, None)
        if reason: stop_reason=reason; break
        stamp=dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        snapshot=out/"snapshots"/stamp
        snapshot.parent.mkdir(parents=True,exist_ok=True)
        try:
            expected={str(args.engine_pid):args.engine_start,str(args.bridge_pid):args.bridge_start}
            remaining_s=deadline-time.time()
            if remaining_s<=0:stop_reason="deadline";break
            poll=ssh_poll(min(args.ssh_timeout,remaining_s),expected)
            state["raw_bytes"]+=poll.get("_raw_bytes",0)
            state.setdefault("child_pids",[]).append(poll.get("_ssh_pid"))
            if state["raw_bytes"]>MAX_RAW_BYTES:stop_reason="raw_output_budget";break
            state["node_process_state"]=poll
            if poll.get("errors"):raise RuntimeError("poll_io_errors="+json.dumps(poll["errors"],ensure_ascii=False))
            if poll.get("head_lag_ms") is not None and poll["head_lag_ms"]>1000:
                stop_reason="head_lag_over_1s";break
            observed={o.get("hash") for o in poll.get("orders",[]) if o.get("hash")}
            state["orders_seen"]=sorted(set(state["orders_seen"])|observed)
            state["actual_sample_count"]=len(state["orders_seen"])
            if not poll.get("expected") or not all(v.get("matches") for v in poll["expected"].values()):
                stop_reason="window_process_exit_or_identity_change";break
            completed=set(state.get("rpc_completed",[])); attempts=state.setdefault("rpc_attempts",{}); fresh_orders=[]
            for o in poll.get("orders",[]):
                h=o.get("hash")
                if h not in completed and int(attempts.get(h,0))<2 and h not in {x.get("hash") for x in fresh_orders}:fresh_orders.append(o)
            fresh_hashes={o["hash"] for o in fresh_orders}
            if not fresh_hashes:
                state["sample_count"]+=1;state["actual_sample_count"]=len(set(state["orders_seen"]))
                state["samples"].append({"utc":stamp,"kind":"light_poll","new_order_count":0,"raw_bytes":0})
                state_path.write_text(json.dumps(state,indent=2)+"\n")
                if time.time()>=deadline:stop_reason="deadline";break
                time.sleep(min(args.interval,max(0,deadline-time.time())))
                continue
            remaining_s=deadline-time.time()
            if remaining_s<=0:stop_reason="deadline";break
            if MAX_RAW_BYTES-state["raw_bytes"]<300*1024*1024:stop_reason="raw_output_budget";break
            missing_qb=[o for o in fresh_orders if o.get("qb") is None]
            fresh_rpc_orders=[o for o in fresh_orders if o.get("qb") is not None]
            stream,raw=ssh_snapshot(args.ssh_target,min(args.ssh_timeout,remaining_s),expected,fresh_rpc_orders)
            if state["raw_bytes"]+raw>MAX_RAW_BYTES:
                stop_reason="raw_output_budget"; break
            cmd=[sys.executable,str(SNAPSHOT_TOOL),"--ingest","--out-dir",str(snapshot)]
            lines=stream.splitlines(keepends=True)
            process_state={}
            if lines:
                try: process_state=json.loads(lines[0])
                except ValueError: pass
            snapshot_records=[]; rpc_records=[]
            rpc_records.extend({"type":"node_rpc_coverage","order_tx_hash":o["hash"],"error":"quote_block_missing","calls":0} for o in missing_qb)
            valid_types={"snapshot_start","file_start","file_chunk","file_end","manifest"}
            for line in lines[1:]:
                if not line.strip():continue
                try: rec=json.loads(line)
                except ValueError: rpc_records.append({"type":"unparsed_node_output","line":line[:1000]});continue
                if rec.get("type") in valid_types:snapshot_records.append(line)
                elif rec.get("type") in ("node_rpc_record","node_rpc_coverage"):rpc_records.append(rec)
                else:rpc_records.append({"type":"unexpected_node_output","record":rec})
            r=subprocess.run(cmd,input="".join(snapshot_records),text=True,capture_output=True,timeout=180)
            if r.returncode: raise RuntimeError("snapshot_ingest: "+r.stderr[-2000:])
            if rpc_records:
                rpc_dir=snapshot/"rpc";rpc_dir.mkdir(exist_ok=True)
                handles={n:(rpc_dir/n).open("a",encoding="utf-8") for n in ("receipts.jsonl","blocks.jsonl","trigger_logs.jsonl","node_rpc_raw.jsonl")}
                try:
                    for x in rpc_records:
                        handles["node_rpc_raw.jsonl"].write(json.dumps(x,separators=(",",":"))+"\n")
                        if x.get("type")!="node_rpc_record":continue
                        method=x.get("method"); result=x.get("result"); h=x.get("order_tx_hash")
                        if method=="eth_getTransactionReceipt":
                            handles["receipts.jsonl"].write(json.dumps({"tx_hash":h,"method":method,"result":result,"error":x.get("error")},separators=(",",":"))+"\n")
                        elif method=="eth_getBlockByNumber" and isinstance(result,dict):
                            handles["blocks.jsonl"].write(json.dumps({"order_tx_hash":h,"number":result.get("number"),"result":result,"error":x.get("error")},separators=(",",":"))+"\n")
                        elif method=="eth_getLogs" and isinstance(result,list):
                            for lg in result:handles["trigger_logs.jsonl"].write(json.dumps({"order_tx_hash":h,**lg},separators=(",",":"))+"\n")
                finally:
                    for f in handles.values():f.close()
            attach_cumulative_rpc(snapshot,out)
            failed_hashes={x.get("order_tx_hash") for x in rpc_records if (x.get("type")=="node_rpc_record" and (x.get("error") is not None or x.get("error_type") or (x.get("method")=="eth_getTransactionReceipt" and x.get("result") is None))) or (x.get("type")=="node_rpc_coverage" and x.get("error"))}
            state["raw_bytes"]+=raw; state["sample_count"]+=1; state["actual_sample_count"]=len(set(state["orders_seen"])); failures=0; last_snapshot=snapshot
            for h in fresh_hashes:attempts[h]=int(attempts.get(h,0))+1
            state["rpc_completed"]=sorted(set(state.get("rpc_completed",[]))|(fresh_hashes-failed_hashes)|{h for h in fresh_hashes if attempts[h]>=2})
            state["rpc_incomplete"]=sorted(set(failed_hashes)-set(state["rpc_completed"]))
            state["node_process_state"]=process_state
            if process_state.get("head_lag_ms") is not None and process_state["head_lag_ms"]>1000:
                stop_reason="head_lag_over_1s"; break
            proc_checks=process_state.get("expected",{})
            if proc_checks and not all(v.get("matches") for v in proc_checks.values()):
                stop_reason="window_process_exit_or_identity_change"; break
            state["samples"].append({"utc":stamp,"snapshot":str(snapshot),"raw_bytes":raw,"ingest":r.stdout.strip()})
            fresh=fresh_hashes
            (out/"current-window-sent-hashes.json").write_text(json.dumps(sorted(set(state["orders_seen"])),indent=2)+"\n")
            rpc_path=out/"rpc-evidence.jsonl"
            if rpc_records:
                with rpc_path.open("a",encoding="utf-8") as f:
                    for record in rpc_records:f.write(json.dumps(record,separators=(",",":"))+"\n")
                with (out/"rpc-query-coverage.jsonl").open("a",encoding="utf-8") as f:
                    for record in rpc_records:
                        if record.get("type")=="node_rpc_coverage":f.write(json.dumps(record,separators=(",",":"))+"\n")
            sample={"utc":stamp,"snapshot":str(snapshot),"raw_bytes":raw,"new_order_count":len(fresh),"node_rpc_records":len(rpc_records),"ingest":r.stdout.strip()}
            if args.capture_dir:
                try:
                    needed=set()
                    for order in fresh_orders:
                        qb=as_num(order.get("qb"))
                        if qb is not None:needed.update(range(qb,qb+8))
                    for rec in rpc_records:
                        if rec.get("method")=="eth_getTransactionReceipt" and isinstance(rec.get("result"),dict):
                            landing=as_num(rec["result"].get("blockNumber"))
                            qb=next((as_num(o.get("qb")) for o in fresh_orders if o.get("hash")==rec.get("order_tx_hash")),None)
                            if qb is not None and landing is not None:
                                needed.update(range(qb,min(landing,qb+31)+1));needed.add(landing)
                    sample["feed_index"]=index_feed(args.capture_dir,out/"decoded_feed.jsonl",needed,out/"node_ws_evidence.jsonl")
                except Exception as exc: sample["feed_index_error"]={"type":type(exc).__name__,"message":str(exc)[:1000]}
            state["samples"].append(sample)
            n=len(set(state["orders_seen"]))
            if report_due(n,previous_report_n):
                attach_cumulative_feed(snapshot,out)
                report_state={"order_count":n,"snapshot":str(snapshot),"status":"ready_for_parent_analysis"}
                if args.artifacts_root: report_state["reports"]=write_competition_report(snapshot,args.artifacts_root,n,sent_hashes=state["orders_seen"])
                (out/"report-threshold.json").write_text(json.dumps(report_state,indent=2)+"\n")
                if report_state.get("reports",{}).get("label","").startswith("[DONE]"):
                    previous_report_n=n
                    state["last_report_order_count"]=n
        except Exception as exc:
            failures+=1
            state.setdefault("errors",[]).append({"utc":stamp,"type":type(exc).__name__,"message":str(exc)[:2000],"retry":failures==1})
            if failures>=2: stop_reason="repeated_snapshot_error"; break
        state["updated_utc"]=dt.datetime.now(dt.timezone.utc).isoformat()
        state["last_snapshot"]=str(last_snapshot) if last_snapshot else None
        state["stop_reason"]="running"
        state_path.write_text(json.dumps(state,indent=2)+"\n")
        if time.time()>=deadline: stop_reason="deadline"; break
        time.sleep(min(args.interval,max(0,deadline-time.time())))
    state["stop_reason"]=stop_reason or "stopped"; state["ended_utc"]=dt.datetime.now(dt.timezone.utc).isoformat()
    if args.artifacts_root:
        actual=len(set(state.get("orders_seen",[])))
        if actual<10 or stop_reason in ("deadline","head_lag_over_1s","window_process_exit_or_identity_change","raw_output_budget","repeated_snapshot_error"):
            try:
                if last_snapshot:
                    attach_cumulative_feed(last_snapshot,out)
                    state["final_reports"]=write_competition_report(last_snapshot,args.artifacts_root,actual,state["stop_reason"],sent_hashes=state["orders_seen"])
                else:write_empty_blocked_report(args.artifacts_root,actual,state["stop_reason"]);state["final_reports"]="blocked_empty"
            except Exception as exc:state.setdefault("errors",[]).append({"phase":"final_report","type":type(exc).__name__,"message":str(exc)[:1000]})
    state["updated_utc"]=state["ended_utc"]
    state["child_pids"]=state.get("child_pids",[])
    state_path.write_text(json.dumps(state,indent=2)+"\n")
    return state

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ssh-target",default="ubuntu@18.191.158.48",help="fixed approved node target")
    ap.add_argument("--out-root",required=True)
    ap.add_argument("--artifacts-root",required=True,help="repository artifacts root for T006 reports")
    ap.add_argument("--capture-dir",required=True,help="local T006-capture directory containing gzip feed frames")
    ap.add_argument("--deadline",default=DEFAULT_DEADLINE)
    ap.add_argument("--interval",type=float,default=60)
    ap.add_argument("--ssh-timeout",type=int,default=45)
    ap.add_argument("--engine-pid",type=int,default=2872824)
    ap.add_argument("--engine-start",type=int,default=23614143)
    ap.add_argument("--bridge-pid",type=int,default=2872842)
    ap.add_argument("--bridge-start",type=int,default=23614165)
    args=ap.parse_args()
    if args.interval<10 or args.interval>300: ap.error("interval must be 10..300 seconds")
    if args.ssh_target!="ubuntu@18.191.158.48": ap.error("T006 target is fixed to ubuntu@18.191.158.48")
    result=run(args); print(json.dumps({k:result[k] for k in ("actual_sample_count","stop_reason","raw_bytes","child_pids","last_snapshot")},ensure_ascii=False))
if __name__=="__main__": main()
