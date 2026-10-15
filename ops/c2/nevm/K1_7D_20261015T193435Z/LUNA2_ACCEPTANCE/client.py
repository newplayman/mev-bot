import fcntl, gzip, hashlib, json, os, time, urllib.error, urllib.request
from collections import OrderedDict

URL = "http://127.0.0.1:8547"
OUT = os.path.dirname(os.path.abspath(__file__))
ROOT = "/data2/t1-fastline-capacity-20261015T100509Z"
MULTI = "/data2/t1-fastline-3day-20261015T114336Z"
R2 = "/data2/c2-nevm-k1-7d-20261015T193435Z/r2"
DEADLINE_TS = 1792136075
ALLOWED = {
    "eth_syncing", "eth_chainId", "eth_blockNumber", "eth_getBlockByNumber",
    "eth_getBlockReceipts", "eth_getCode", "eth_getStorageAt", "eth_getBalance",
    "eth_getTransactionByHash", "eth_getTransactionReceipt", "eth_getLogs",
    "eth_call", "eth_estimateGas", "debug_traceCall", "debug_traceTransaction"
}

class FatalRPC(RuntimeError):
    pass

def canon(method, params):
    def norm(v):
        if isinstance(v,str) and v.startswith("0x"): return v.lower()
        if isinstance(v,list): return [norm(x) for x in v]
        if isinstance(v,dict): return {k:norm(v[k]) for k in sorted(v)}
        return v
    p = norm(json.loads(json.dumps(params, sort_keys=True)))
    if method == "eth_getLogs" and p and isinstance(p[0], dict):
        topics = p[0].get("topics")
        if topics and isinstance(topics[0], list): topics[0] = sorted(topics[0])
    return method + "|" + json.dumps(p, sort_keys=True, separators=(",", ":"))

class RPCClient:
    def __init__(self, outdir=OUT, min_interval=0.22, offline=False):
        self.out = outdir
        self.offline = offline
        self.cache_unknown = {"pending":0,"errors":0,"bad_lines":0,"missing_raw":0,"bad_sha_metadata":0}
        self.unknown_keys = {}
        self.cache_unknown_details = []
        os.makedirs(self.out + "/resp", exist_ok=True)
        self.counter_path = self.out + "/seq.counter"
        if not os.path.exists(self.counter_path):
            with open(self.counter_path, "x") as f:
                f.write("0\n"); f.flush(); os.fsync(f.fileno())
        self.seq_lock = open(self.out + "/seq.lock", "a+")
        self.rate_lock = open(self.out + "/rate.lock", "a+")
        self.ledger = open(self.out + "/requests.jsonl", "a", buffering=1)
        self.pid = os.getpid()
        self.min_interval = min_interval
        self.last_health = 0.0
        self.cache = {}
        self.live_cache = OrderedDict()
        self.live_cache_bytes = 0
        self.live_cache_max_bytes = 256 * 1024 * 1024
        self.live_cache_max_item = 8 * 1024 * 1024
        self.cache_sources = [outdir, "/data2/c2-nevm-k1-7d-20261015T193435Z/luna1/run2", R2, "/data2/c2-nevm-k1-7d-20261015T193435Z/luna1", "/data2/c2-nevm-k1-7d-20261015T193435Z", ROOT, MULTI, MULTI+"/d1", MULTI+"/d2", MULTI+"/d3"]
        self._index_sources()
        self._write_cache_index()
        if not self.offline: self.check_health(force=True)

    def _live_put(self,key,value):
        method,parsed=value[2],value[1]
        if method=="eth_getLogs":return
        try:size=len(json.dumps(parsed,separators=(",",":")))
        except Exception:return
        if size>self.live_cache_max_item:return
        old=self.live_cache.pop(key,None)
        if old:self.live_cache_bytes-=old[3]
        self.live_cache[key]=(value[0],parsed,method,size)
        self.live_cache_bytes+=size
        while self.live_cache_bytes>self.live_cache_max_bytes and self.live_cache:
            _,old=self.live_cache.popitem(last=False);self.live_cache_bytes-=old[3]

    def _index_sources(self):
        for root in self.cache_sources:
            p = root + "/requests.jsonl"
            if not os.path.isfile(p): continue
            byseq = {}
            with open(p, "rb") as f:
                for rawline in f:
                    try:
                        line=rawline.decode("utf-8").strip()
                        if not line: continue
                        r=json.loads(line); seq=int(r["seq"]); status=r.get("status")
                        slot=byseq.setdefault(seq,{})
                        if r.get("request_body"):
                            body=json.loads(r["request_body"])
                            if body.get("method")!=r.get("method"): raise ValueError("request method mismatch")
                            slot["request"]=(r,canon(r["method"],body.get("params",[])))
                        if ((status in ("COMPLETED","CACHE_HIT")) or (status is None and r.get("resp_sha256"))) and not r.get("http_err"):
                            slot["response"]=r
                        elif status=="ERROR" or r.get("http_err"):
                            slot["error"]=True
                        elif status=="PENDING":
                            slot["pending"]=True
                    except Exception:
                        self.cache_unknown["bad_lines"]+=1
            for seq,slot in byseq.items():
                r=slot.get("response"); req=slot.get("request")
                if r is None:
                    reason="error" if slot.get("error") else "pending" if slot.get("pending") else None
                    if reason:
                        self.cache_unknown["errors" if reason=="error" else "pending"]+=1
                        req=slot.get("request")
                        detail={"source_root":root,"seq":seq,"method":req[0].get("method") if req else None,"key_sha256":hashlib.sha256(req[1].encode()).hexdigest() if req else None,"status":"UNKNOWN","reason":reason}
                        self.cache_unknown_details.append(detail)
                        if req: self.unknown_keys.setdefault(req[1],detail)
                    continue
                if req is None or not r.get("resp_sha256"):
                    self.cache_unknown["bad_sha_metadata"]+=1;continue
                request,key=req
                if request.get("method")!=r.get("method"):
                    self.cache_unknown["bad_sha_metadata"]+=1;continue
                base=root+"/resp/%06d.json"%seq
                if not os.path.isfile(base) and os.path.isfile(base+".gz"): base += ".gz"
                if not os.path.isfile(base): self.cache_unknown["missing_raw"]+=1;continue
                # SHA is verified at lookup before the response can be replayed.
                self.cache.setdefault(key,(root,seq,base,r["resp_sha256"]))

    def _write_cache_index(self):
        counts={"sources":self.cache_sources,"indexed_entries_sha_pending_validation":len(self.cache),"sha_verified_on_lookup":True,"unknown":self.cache_unknown,"unknown_requests":self.cache_unknown_details}
        path=self.out+"/cache_index.json"
        with open(path,"w") as f: json.dump(counts,f,indent=2,sort_keys=True);f.write("\n");f.flush();os.fsync(f.fileno())

    def _next_seq(self):
        fcntl.flock(self.seq_lock, fcntl.LOCK_EX)
        try:
            try:
                n = int(open(self.counter_path).read().strip())
            except Exception:
                n = 0
            n += 1
            with open(self.counter_path, "w") as f:
                f.write(str(n) + "\n"); f.flush(); os.fsync(f.fileno())
            return n
        finally:
            fcntl.flock(self.seq_lock, fcntl.LOCK_UN)

    def _append(self, rec):
        self.ledger.write(json.dumps(rec, separators=(",", ":")) + "\n")
        self.ledger.flush()
        os.fsync(self.ledger.fileno())

    def _save_raw(self, seq, raw):
        path = self.out + "/resp/%06d.json" % seq
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        with os.fdopen(fd, "wb") as f:
            f.write(raw); f.flush(); os.fsync(f.fileno())
        return path

    def _pace(self):
        fcntl.flock(self.rate_lock, fcntl.LOCK_EX)
        try:
            self.rate_lock.seek(0)
            s = self.rate_lock.read().strip()
            prev = float(s) if s else 0.0
            now = time.time()
            slot = max(now, prev + self.min_interval)
            self.rate_lock.seek(0); self.rate_lock.truncate()
            self.rate_lock.write(repr(slot)); self.rate_lock.flush(); os.fsync(self.rate_lock.fileno())
        finally:
            fcntl.flock(self.rate_lock, fcntl.LOCK_UN)
        delay = slot - time.time()
        if delay > 0:
            time.sleep(delay)

    def _raw_call(self, method, params, is_health=False, timeout=120):
        if time.time() >= DEADLINE_TS:
            raise FatalRPC("absolute deadline reached")
        if method not in ALLOWED:
            raise FatalRPC("method outside read-only whitelist: " + str(method))
        seq = self._next_seq()
        body = json.dumps({"jsonrpc":"2.0","id":seq,"method":method,"params":params}, separators=(",",":"))
        t0 = time.time()
        self._append({"seq":seq,"run_pid":self.pid,"ts_request":t0,"method":method,"request_body":body,
                      "status":"PENDING","is_health":is_health})
        self._pace()
        raw = b""; http_err = None
        try:
            req = urllib.request.Request(URL, data=body.encode(), headers={"Content-Type":"application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as e:
            try: raw = e.read()
            except Exception: raw = b""
            http_err = "HTTPError %s %s" % (e.code, e.reason)
        except Exception as e:
            http_err = repr(e)
        t1 = time.time()
        sha = hashlib.sha256(raw).hexdigest() if raw else None
        saved = self._save_raw(seq, raw) if raw else None
        self._append({"seq":seq,"run_pid":self.pid,"ts_request":t0,"ts_response":t1,"dt":round(t1-t0,4),
                      "method":method,"resp_sha256":sha,"resp_bytes":len(raw),"raw_path":saved,
                      "http_err":http_err,"status":"COMPLETED" if not http_err else "ERROR","is_health":is_health})
        if http_err:
            raise FatalRPC("transport/HTTP failure; fail-closed: " + http_err + " seq=" + str(seq))
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except Exception as e:
            raise FatalRPC("invalid JSON response; fail-closed seq=%s %r" % (seq,e))
        return seq, parsed

    def check_health(self, force=False):
        now = time.monotonic()
        if not force and now - self.last_health <= 8.0:
            return
        seq, sync = self._raw_call("eth_syncing", [], is_health=True)
        if sync.get("result") is not False:
            raise FatalRPC("health failure: eth_syncing must be strictly false seq=" + str(seq))
        seq, chain = self._raw_call("eth_chainId", [], is_health=True)
        try: cid = int(chain.get("result"), 16)
        except Exception: cid = -1
        if cid != 4663:
            raise FatalRPC("health failure: chainId=%s expected=4663 seq=%s" % (cid,seq))
        seq, head = self._raw_call("eth_blockNumber", [], is_health=True)
        try: head_n = int(head.get("result"),16)
        except Exception: raise FatalRPC("health failure: malformed eth_blockNumber seq=" + str(seq))
        seq, latest = self._raw_call("eth_getBlockByNumber", ["latest", False], is_health=True)
        b = latest.get("result")
        if not b or "timestamp" not in b:
            raise FatalRPC("health failure: latest execution header missing timestamp seq=" + str(seq))
        lag = time.time() - int(b["timestamp"],16)
        if lag > 30.0 or lag < -5.0:
            raise FatalRPC("health failure: head=%s latest=%s execution_lag=%.3fs" % (head_n,b.get("number"),lag))
        self.last_health = time.monotonic()

    def call(self, method, params, timeout=120):
        if not self.offline and method in ("eth_syncing","eth_chainId","eth_blockNumber") and params == [] and method != "eth_blockNumber":
            return self._raw_call(method, params, timeout=timeout)
        if not self.offline: self.check_health()
        key = canon(method, params)
        if key in self.live_cache:
            v=self.live_cache.pop(key);self.live_cache[key]=v
            return v[0],v[1]
        found = self.cache.get(key) if self.offline or not any(x == "latest" for x in params if isinstance(x,str)) else None
        if found:
            root, src_seq, src_path, expected_sha = found
            if src_path.endswith(".gz"):
                with gzip.open(src_path,"rb") as f: raw=f.read()
            else:
                with open(src_path,"rb") as f: raw=f.read()
            actual = hashlib.sha256(raw).hexdigest()
            if actual != expected_sha:
                raise FatalRPC("cached response SHA mismatch: %s seq=%s" % (root,src_seq))
            seq = self._next_seq()
            body = json.dumps({"jsonrpc":"2.0","id":seq,"method":method,"params":params},separators=(",",":"))
            saved = self._save_raw(seq,raw)
            self._append({"seq":seq,"run_pid":self.pid,"ts_request":time.time(),"method":method,"request_body":body,
                          "resp_sha256":actual,"resp_bytes":len(raw),"raw_path":saved,"status":"CACHE_HIT",
                          "source_root":root,"source_seq":src_seq,"source_path":src_path,"is_health":False})
            try:
                parsed=json.loads(raw.decode("utf-8"))
                self._live_put(key,(seq,parsed,method))
                return seq,parsed
            except Exception as e: raise FatalRPC("cached JSON invalid: %r" % e)
        if self.offline: raise FatalRPC("offline cache miss; request remains UNKNOWN: "+method+" "+json.dumps(params,sort_keys=True))
        if key in self.unknown_keys:
            detail=self.unknown_keys[key]
            raise FatalRPC("prior cache request is UNKNOWN; fail-closed without duplicate RPC: "+json.dumps(detail,sort_keys=True))
        seq,parsed=self._raw_call(method,params,timeout=timeout)
        self._live_put(key,(seq,parsed,method))
        return seq,parsed
