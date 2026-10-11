#!/usr/bin/env python3
"""R044D root-gate-only JSON-RPC collector with a durable, task-local budget."""
from __future__ import annotations
import hashlib, json, os, time, urllib.request, urllib.error
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
READY = ROOT / 'out/r044d/ROOT_GATE_READY.json'
ALLOWED = {'eth_call', 'eth_getCode', 'eth_getBlockByNumber'}
ECONOMIC_CAP = 500

class Stop(RuntimeError): pass
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl): return None

def sha(b: bytes) -> str: return hashlib.sha256(b).hexdigest()
def utc() -> str: return datetime.now(timezone.utc).isoformat()

class Collector:
    def __init__(self, root: Path, transport=None):
        self.root = root; self.root.mkdir(parents=True, exist_ok=True)
        self.requests = self.root/'requests'; self.raw = self.root/'raw'
        self.requests.mkdir(exist_ok=True); self.raw.mkdir(exist_ok=True)
        self.ledger = self.root/'ledger.jsonl'; self.status = self.root/'status.json'
        ready = json.loads(READY.read_text())
        if ready.get('status') != 'READY' or ready.get('task') != 'R044D': raise Stop('R044D READY missing or mismatched')
        self.endpoint = ready.get('endpoint')
        if not isinstance(self.endpoint, str) or not self.endpoint.startswith(('http://127.0.0.1:', 'http://localhost:')): raise Stop('localhost endpoint required')
        self.cap = min(int(ready.get('remaining_task_elements', ready.get('cap_elements', 0))), 2999)
        if not 0 < self.cap <= 2999: raise Stop('R044D remaining task cap invalid')
        from datetime import datetime, timezone
        deadline=datetime.fromisoformat(ready['deadline_utc'].replace('Z','+00:00'))
        if datetime.now(timezone.utc)>=deadline: raise Stop('R044D wrapper deadline passed')
        self.count = 0; self.economic_count = 0; self.locked = False; self.last = 0.0; self.last_interval = 0.0
        if self.ledger.exists():
            rows = [json.loads(x) for x in self.ledger.read_text().splitlines() if x.strip()]
            dispatched = set()
            terminal = set()
            for x in rows:
                rid=x.get('request_id')
                if x.get('state') == 'dispatched':
                    self.count += int(x.get('elements',0)); dispatched.add(rid)
                    if x.get('budget_class') == 'economic': self.economic_count += int(x.get('elements',0))
                if x.get('state') in {'complete','error','locked'}: terminal.add(rid)
                if x.get('state') == 'locked' or x.get('locked'): self.locked=True
                if x.get('state') == 'dispatched':
                    try: self.last=max(self.last,datetime.fromisoformat(x['time_utc']).timestamp())
                    except Exception: self.locked=True
            if dispatched-terminal: self.locked=True
        self.transport = transport or self._transport

    def _transport(self, body):
        # Explicit empty proxy configuration prevents inherited proxy use.
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        req=urllib.request.Request(self.endpoint,data=body,headers={'Content-Type':'application/json'})
        try:
            with opener.open(req, timeout=25) as r: return r.status,r.read()
        except urllib.error.HTTPError as e: return e.code,e.read()

    def batch(self, calls, budget_class='standard'):
        if not 1 <= len(calls) <= 12: raise ValueError('batch size must be 1..12')
        if budget_class not in {'standard','economic'}: raise ValueError('invalid budget class')
        if any(m not in ALLOWED for m,_ in calls): raise ValueError('RPC method not allowlisted')
        if self.locked: raise Stop('collector latched locked; no retries')
        if self.count+len(calls)>self.cap: raise Stop('task cumulative element cap would be exceeded')
        if budget_class=='economic' and self.economic_count+len(calls)>ECONOMIC_CAP: raise Stop('economic subbudget would be exceeded')
        now=time.time()
        if self.last and now-self.last < self.last_interval: time.sleep(self.last_interval-(now-self.last))
        seq=self.count+1; rid=f'r044d-{seq:05d}'
        payload=[{'jsonrpc':'2.0','id':f'{rid}-{i}','method':m,'params':p} for i,(m,p) in enumerate(calls)]
        body=json.dumps(payload,separators=(',',':')).encode()
        reqpath=self.requests/f'{rid}.json'; rawpath=self.raw/f'{rid}.json'
        if reqpath.exists() or rawpath.exists(): raise Stop('refuse request/raw overwrite')
        with reqpath.open('xb') as f: f.write(body); f.flush(); os.fsync(f.fileno())
        entry={'request_id':rid,'time_utc':utc(),'methods':[m for m,_ in calls], 'elements':len(calls),'budget_class':budget_class,'request_sha256':sha(body),'request_path':str(reqpath.relative_to(self.root)),'state':'dispatched'}
        with self.ledger.open('a') as f: f.write(json.dumps(entry,sort_keys=True)+'\n'); f.flush(); os.fsync(f.fileno())
        self.count+=len(calls)
        if budget_class=='economic': self.economic_count+=len(calls)
        self.last=time.time(); self.last_interval=len(calls)/12
        self.status.write_text(json.dumps({'status':'dispatching','elements_dispatched':self.count,'economic_elements':self.economic_count,'cap':self.cap},sort_keys=True)+'\n')
        try: status,raw=self.transport(body)
        except Exception as e: status=0; raw=(type(e).__name__+': '+str(e)).encode()
        with rawpath.open('xb') as f: f.write(raw); f.flush(); os.fsync(f.fileno())
        parsed=None
        try: parsed=json.loads(raw)
        except Exception: pass
        items=parsed if isinstance(parsed,list) else [parsed] if isinstance(parsed,dict) else []
        byid={x.get('id'):x for x in items if isinstance(x,dict)}
        expected={x['id'] for x in payload}
        rpcerrs=[x.get('error') for x in items if isinstance(x,dict) and x.get('error')]
        quotaerr=any((e.get('code') in {-32005,-32016,429} or any(t in str(e.get('message','')).lower() for t in ['quota','rate limit','too many requests'])) for e in rpcerrs)
        unknown_rpcerr=any('revert' not in str(e.get('message','')).lower() for e in rpcerrs)
        bad=status!=200 or len(items)!=len(payload) or set(byid)!=expected or quotaerr or unknown_rpcerr
        done={'request_id':rid,'response_time_utc':utc(),'http_status':status,'response_sha256':sha(raw),'raw_path':str(rawpath.relative_to(self.root)),'state':'locked' if bad else 'complete','locked':bool(bad),'error':'quota_or_transport_or_id_or_rpc_error' if bad else None}
        with self.ledger.open('a') as f: f.write(json.dumps(done,sort_keys=True)+'\n'); f.flush(); os.fsync(f.fileno())
        if bad:
            self.locked=True; self.status.write_text(json.dumps({'status':'locked','elements_dispatched':self.count,'economic_elements':self.economic_count,'cap':self.cap,'failed_request_id':rid},sort_keys=True)+'\n')
            raise Stop('HTTP/RPC/ID ambiguity; locked without retry')
        return [byid[x['id']].get('result') if 'error' not in byid[x['id']] else {'rpc_error':byid[x['id']]['error']} for x in payload]
