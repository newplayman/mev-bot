import json, time, urllib.request, os, threading

URL = "http://192.168.3.111:8547"
MIN_INTERVAL = 0.50  # 严格单并发且请求间隔 >= 0.5s
BUDGET = int(os.environ.get("T1R_BUDGET", "10000"))
HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, "rpc_log.jsonl")

_last = [0.0]
_n = [0]
_lock = threading.Lock()

class RpcError(Exception):
    def __init__(self, err):
        super().__init__(json.dumps(err))
        self.err = err

def rpc(method, params, label="", log=True, timeout=30):
    with _lock:
        if _n[0] >= BUDGET:
            raise RuntimeError("request budget exhausted")
        wait = MIN_INTERVAL - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
        _n[0] += 1
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
        req = urllib.request.Request(URL, body, {"content-type": "application/json"})
        t0 = time.time()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                resp = json.loads(r.read())
        except Exception as e:
            resp = {"transport_error": repr(e)}
        if log:
            with open(LOG, "a", encoding="utf-8") as f:
                f.write(json.dumps({
                    "t": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "label": label,
                    "method": method,
                    "params": params if len(json.dumps(params)) < 4000 else "<%d bytes>" % len(json.dumps(params)),
                    "resp": resp if len(json.dumps(resp)) < 6000 else {"truncated_len": len(json.dumps(resp)), "head": json.dumps(resp)[:300]},
                    "secs": round(time.time() - t0, 3)
                }) + "\n")
        return resp

def call(method, params, label=""):
    r = rpc(method, params, label)
    if "result" in r:
        return r["result"]
    raise RpcError(r.get("error", r))

def count():
    return _n[0]

def ec(to, data, blk="latest", label=""):
    blk_str = hex(blk) if isinstance(blk, int) else blk
    return call("eth_call", [{"to": to, "data": data}, blk_str], label)

def ecs(to, data, blk="latest", label=""):
    try:
        return ec(to, data, blk, label)
    except Exception:
        return None
