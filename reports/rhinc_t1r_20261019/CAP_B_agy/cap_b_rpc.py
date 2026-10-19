"""CAP_B read-only RPC helper.
Home archive node only (http://192.168.3.111:8547), single-thread, >=0.55s spacing.
Logs appended to reports/rhinc_t1r_20261019/CAP_B/rpc_log.jsonl
"""
import json, time, urllib.request, os, threading

URL = "http://192.168.3.111:8547"
MIN_INTERVAL = 0.55
HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, "rpc_log.jsonl")
_last = [0.0]
_n = [0]
_lock = threading.Lock()

class RpcError(Exception):
    def __init__(self, err):
        super().__init__(json.dumps(err))
        self.err = err

def rpc(method, params, label="", timeout=30):
    with _lock:
        wait = MIN_INTERVAL - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
        _n[0] += 1
        body = json.dumps({"jsonrpc": "2.0", "id": _n[0], "method": method, "params": params}).encode()
        req = urllib.request.Request(URL, body, {"content-type": "application/json"})
        t0 = time.time()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                resp = json.loads(r.read())
        except Exception as e:
            resp = {"transport_error": repr(e)}
        
        # log to CAP_B/rpc_log.jsonl
        log_entry = {
            "t": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "label": label,
            "method": method,
            "params": params if len(json.dumps(params)) < 4000 else "<%d bytes>" % len(json.dumps(params)),
            "resp": resp if len(json.dumps(resp)) < 6000 else {"truncated_len": len(json.dumps(resp)), "head": json.dumps(resp)[:300]},
            "secs": round(time.time() - t0, 3)
        }
        with open(LOG, "a") as f:
            f.write(json.dumps(log_entry) + "\n")
        
        return resp

def call(method, params, label=""):
    r = rpc(method, params, label)
    if "result" in r:
        return r["result"]
    raise RpcError(r.get("error", r))

def count():
    return _n[0]
