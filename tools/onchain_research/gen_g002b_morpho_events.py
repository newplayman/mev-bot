#!/usr/bin/env python3
"""Collect Morpho Liquidate event logs over the collector's frozen seven-day range."""
from __future__ import annotations
import argparse
import datetime as dt
import fcntl
import gzip
import json
import threading
import time
from pathlib import Path
from typing import Any, Dict, List
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.onchain_research.gen_g002b_collect import (
    POOL_DB, RPC_CAPTURE, RunLock, _install_error_capture, _make_client, utc_now,
)

MORPHO = "0x9d53d5e3bd5e8d4cbfa6db1ca238aea02e651010"
LIQUIDATE_TOPIC = "0xa4946ede45d0c6f06a0f5ce92c9ad3b4751452d2fe0e25010783bcab57a67e41"
SPAN = 5000

def _coverage(ranges: List[List[int]], lo: int, hi: int) -> Dict[str, Any]:
    merged: List[List[int]] = []
    for a, b in sorted(ranges):
        a, b = max(a, lo), min(b, hi)
        if a > b: continue
        if not merged or a > merged[-1][1] + 1: merged.append([a, b])
        else: merged[-1][1] = max(merged[-1][1], b)
    gaps=[]; cursor=lo
    for a,b in merged:
        if a>cursor:gaps.append([cursor,a-1])
        cursor=max(cursor,b+1)
    if cursor<=hi:gaps.append([cursor,hi])
    covered=sum(b-a+1 for a,b in merged)
    prefix=max(0,min(hi,merged[0][1])-lo+1) if merged and merged[0][0]<=lo else 0
    return {'covered_blocks':covered,'contiguous_prefix_blocks':prefix,'full_window_complete':covered==hi-lo+1 and not gaps,'gap_ranges':gaps}

def _save_raw(raw_dir: Path, alias: str, lo: int, hi: int, sent: str, response: Any) -> str:
    raw_dir.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    path = raw_dir / f"{stamp}_{alias}_{lo}_{hi}.json.gz"
    payload = {"request_utc": sent, "response_utc": utc_now(), "endpoint_alias": alias,
               "method": "eth_getLogs", "params":[{"fromBlock":hex(lo),"toBlock":hex(hi),"address":MORPHO,"topics":[LIQUIDATE_TOPIC]}],
               "response": response}
    with gzip.open(path, "wt", encoding="utf-8", compresslevel=1) as out:
        json.dump(payload, out, separators=(",", ":"))
    return str(path)

class EventScan:
    def __init__(self, run_dir: Path):
        self.run_dir=run_dir; self.raw=run_dir/'raw'; self.manifest=run_dir/'manifest.jsonl'
        self.lock=threading.Lock(); self.stats={'range_calls':0,'http_calls':0,'events':0,'failures':0}
        self.clients={a:_make_client(a,POOL_DB) for a in ('rh_pocket','rh_official')}
        self.window=json.loads((run_dir/'window.json').read_text())
        self.done=[]
        if self.manifest.exists():
            for line in self.manifest.read_text().splitlines():
                try:
                    row=json.loads(line)
                    if row.get('ok') and row.get('leaf_success'): self.done.append((row['from_block'],row['to_block']))
                except Exception: pass
    def covered(self,lo,hi):
        cursor=lo
        for a,b in sorted(self.done):
            if b<cursor: continue
            if a>cursor: return False
            cursor=max(cursor,b+1)
            if cursor>hi: return True
        return cursor>hi
    def append(self,row):
        with self.lock:
            with self.manifest.open('a',encoding='utf-8') as f:f.write(json.dumps(row,separators=(',',':'))+'\n')
    def fetch(self,preferred,lo,hi):
        filt={'fromBlock':hex(lo),'toBlock':hex(hi),'address':MORPHO,'topics':[LIQUIDATE_TOPIC]}; params=[filt]
        attempts=[]; result=None; used=None; path=None
        for alias in (preferred,'rh_official' if preferred=='rh_pocket' else 'rh_pocket'):
            client=self.clients[alias]; sent=utc_now(); _install_error_capture()
            RPC_CAPTURE.context={'directory':str(self.raw/'errors'),'alias':alias,'method':'eth_getLogs','params':params,'request_utc':sent,'http_attempts':[]}
            try:
                result=client.request('eth_getLogs',params,span_blocks=hi-lo); used=alias
                path=_save_raw(self.raw,alias,lo,hi,sent,result)
                attempts.append({'alias':alias,'http_attempts':RPC_CAPTURE.context.get('http_attempts',[]),'ok':True})
                break
            except Exception as e:
                ctx=RPC_CAPTURE.context or {}
                attempts.append({'alias':alias,'error':type(e).__name__+':'+str(e),'http_attempts':ctx.get('http_attempts',[]),'raw_error_path':ctx.get('error_raw_path')})
            finally: RPC_CAPTURE.context=None
        self.stats['range_calls']+=1; self.stats['http_calls']+=sum(len(a.get('http_attempts',[])) for a in attempts)
        if result is None:
            self.append({'from_block':lo,'to_block':hi,'ok':False,'leaf_success':False,'attempts':attempts})
            if hi-lo+1>128:
                mid=(lo+hi)//2; self.fetch(preferred,lo,mid); self.fetch('rh_official' if preferred=='rh_pocket' else 'rh_pocket',mid+1,hi)
            else:self.stats['failures']+=1
            return
        logs=result.get('result',[])
        cap=9000 if used=='rh_official' else 15000
        if not isinstance(logs,list) or len(logs)>=cap:
            self.append({'from_block':lo,'to_block':hi,'ok':True,'leaf_success':False,'split':True,'log_count':len(logs) if isinstance(logs,list) else None,'raw_path':path,'attempts':attempts})
            if hi-lo+1>128:
                mid=(lo+hi)//2; self.fetch(used,lo,mid); self.fetch('rh_official' if used=='rh_pocket' else 'rh_pocket',mid+1,hi)
            else:self.stats['failures']+=1
            return
        self.append({'from_block':lo,'to_block':hi,'ok':True,'leaf_success':True,'log_count':len(logs),'raw_path':path,'endpoint_alias':used,'attempts':attempts})
        self.done.append((lo,hi));self.stats['events']+=len(logs)
    def run(self):
        lo,hi=self.window['start_block'],self.window['head_block']; ranges=[];cur=lo
        while cur<=hi:
            end=min(hi,cur+SPAN-1)
            if not self.covered(cur,end):ranges.append((cur,end))
            cur=end+1
        pending=list(ranges); qlock=threading.Lock();started=time.monotonic();finished=0
        def worker(alias):
            nonlocal finished
            while True:
                with qlock:
                    if not pending:return
                    a,b=pending.pop(0)
                self.fetch(alias,a,b)
                with qlock:
                    finished+=1;n=finished
                if n%100==0:print(json.dumps({'morpho_base_completed':n,'total':len(ranges),**self.stats,'elapsed_s':round(time.monotonic()-started,1)}),flush=True)
        ts=[threading.Thread(target=worker,args=(a,)) for a in ('rh_pocket','rh_official')]
        for t in ts:t.start()
        for t in ts:t.join()
        cov=_coverage(self.done,lo,hi)
        rows=[json.loads(x) for x in self.manifest.read_text().splitlines() if x.strip()]
        summary={'window':self.window,'total_blocks':hi-lo+1,**cov,'base_requests_to_do':len(ranges),
                 'manifest_rows':len(rows),'successful_leaf_ranges':sum(bool(r.get('ok') and r.get('leaf_success')) for r in rows),
                 'http_attempts':sum(len(a.get('http_attempts',[])) for r in rows for a in r.get('attempts',[])),
                 **self.stats,'elapsed_s':round(time.monotonic()-started,1)}
        (self.run_dir/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
        print(json.dumps({'FINAL':summary},sort_keys=True),flush=True)

def main():
    p=argparse.ArgumentParser();p.add_argument('--source-run-dir',required=True);p.add_argument('--out-dir',required=True);p.add_argument('--resume',action='store_true');args=p.parse_args()
    source=Path(args.source_run_dir);out=Path(args.out_dir)
    if args.resume:
        if not out.is_dir() or not (out/'window.json').exists(): raise SystemExit('resume requires existing event run directory/window')
        if json.loads((out/'window.json').read_text()) != json.loads((source/'window.json').read_text()): raise SystemExit('frozen event window mismatch')
    else:
        out.mkdir(parents=True,exist_ok=False)
        (out/'window.json').write_text((source/'window.json').read_text())
    # One process per output directory; lock file is intentionally retained.
    with RunLock(out): EventScan(out).run()
if __name__=='__main__':main()
