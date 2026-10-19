"""CAP_A RPC helper.
Provides strict, rate-limited RPC clients for:
1. RH home archive node (http://192.168.3.111:8547), interval >= 0.5s, single-thread.
2. Ethereum L1 public node (https://ethereum-rpc.publicnode.com), interval >= 1.5s, budget <= 100.
Logs are written to CAP_A/rh_rpc_log.jsonl and CAP_A/l1_rpc_log.jsonl respectively.
"""
import json
import os
import sys
import threading
import time
import urllib.request
import urllib.error

HERE = os.path.dirname(os.path.abspath(__file__))
RH_LOG = os.path.join(HERE, "rh_rpc_log.jsonl")
L1_LOG = os.path.join(HERE, "l1_rpc_log.jsonl")

RH_URL = "http://192.168.3.111:8547"
RH_MIN_INTERVAL = 0.55  # >= 0.5s
RH_BUDGET = 10000

L1_URL = "https://ethereum-rpc.publicnode.com"
L1_MIN_INTERVAL = 1.6   # >= 1.5s
L1_BUDGET = 100         # strict <= 100

class RpcError(Exception):
    def __init__(self, err):
        super().__init__(json.dumps(err) if isinstance(err, (dict, list)) else str(err))
        self.err = err

class RhClient:
    def __init__(self):
        self.lock = threading.Lock()
        self.last_ts = 0.0
        self.count = 0

    def rpc(self, method, params, label=""):
        with self.lock:
            if self.count >= RH_BUDGET:
                raise RuntimeError("RH request budget exhausted")
            now = time.time()
            wait = RH_MIN_INTERVAL - (now - self.last_ts)
            if wait > 0:
                time.sleep(wait)
            self.last_ts = time.time()
            self.count += 1
            body = json.dumps({"jsonrpc": "2.0", "id": self.count, "method": method, "params": params}).encode()
            req = urllib.request.Request(RH_URL, body, {"content-type": "application/json"})
            t0 = time.time()
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    resp = json.loads(r.read())
            except Exception as e:
                resp = {"transport_error": repr(e)}
            
            with open(RH_LOG, "a") as f:
                f.write(json.dumps({
                    "t": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "label": label,
                    "method": method,
                    "params": params if len(json.dumps(params)) < 3000 else f"<{len(json.dumps(params))} bytes>",
                    "resp": resp if len(json.dumps(resp)) < 4000 else {"head": json.dumps(resp)[:300], "len": len(json.dumps(resp))},
                    "secs": round(time.time() - t0, 3)
                }) + "\n")
            
            if "result" in resp:
                return resp["result"]
            raise RpcError(resp.get("error", resp))

class L1Client:
    def __init__(self):
        self.lock = threading.Lock()
        self.last_ts = 0.0
        self.count = 0
        self.consecutive_errors = 0
        self.stopped = False
        self.stop_reason = ""

    def rpc(self, method, params, label=""):
        with self.lock:
            if self.stopped:
                raise RuntimeError(f"L1 RPC stopped: {self.stop_reason}")
            if self.count >= L1_BUDGET:
                self.stopped = True
                self.stop_reason = "L1 request budget (100) exhausted"
                raise RuntimeError(self.stop_reason)
            
            now = time.time()
            wait = L1_MIN_INTERVAL - (now - self.last_ts)
            if wait > 0:
                time.sleep(wait)
            self.last_ts = time.time()
            self.count += 1
            body = json.dumps({"jsonrpc": "2.0", "id": self.count, "method": method, "params": params}).encode()
            req = urllib.request.Request(L1_URL, body, {
                "content-type": "application/json",
                "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"
            })
            t0 = time.time()
            http_code = 200
            resp = None
            try:
                with urllib.request.urlopen(req, timeout=20) as r:
                    http_code = r.getcode()
                    resp = json.loads(r.read())
                self.consecutive_errors = 0
            except urllib.error.HTTPError as e:
                http_code = e.code
                resp = {"http_error": e.code, "reason": e.reason}
                if 400 <= e.code < 500:
                    self.stopped = True
                    self.stop_reason = f"HTTP {e.code} received"
                self.consecutive_errors += 1
            except Exception as e:
                resp = {"transport_error": repr(e)}
                self.consecutive_errors += 1

            if self.consecutive_errors >= 3:
                self.stopped = True
                self.stop_reason = f"Consecutive errors reached {self.consecutive_errors}"

            with open(L1_LOG, "a") as f:
                f.write(json.dumps({
                    "t": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "label": label,
                    "method": method,
                    "params": params if len(json.dumps(params)) < 3000 else f"<{len(json.dumps(params))} bytes>",
                    "http_code": http_code,
                    "resp": resp if len(json.dumps(resp)) < 4000 else {"head": json.dumps(resp)[:300], "len": len(json.dumps(resp))},
                    "secs": round(time.time() - t0, 3),
                    "req_num": self.count,
                    "consecutive_errors": self.consecutive_errors
                }) + "\n")

            if resp and "result" in resp:
                return resp["result"]
            raise RpcError(resp.get("error", resp) if resp else "Empty response")

rh_client = RhClient()
l1_client = L1Client()
