import json, time, urllib.request, urllib.error, sys, os
sys.path.insert(0, os.path.dirname(__file__))
from keccak_topic import keccak256
def sel(sig): return "0x" + keccak256(sig.encode()).hex()[:8]
class R:
    def __init__(self, url, rps=1.5):
        self.url, self.gap, self.last = url, 1 / rps, 0.0
    def call(self, method, params, retries=4):
        for a in range(retries):
            dt = time.time() - self.last
            if dt < self.gap: time.sleep(self.gap - dt)
            self.last = time.time()
            req = urllib.request.Request(self.url, json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode(),
                  {"content-type": "application/json", "user-agent": "onchain-research-t5/1.0"})
            try:
                d = json.loads(urllib.request.urlopen(req, timeout=40).read())
            except urllib.error.HTTPError as e:
                if e.code in (429, 502, 503, 504): time.sleep(4 * 2 ** a); continue
                return {"error": f"HTTP {e.code}"}
            except Exception as e:
                time.sleep(2); last = str(e); continue
            return d
        return {"error": "retries"}
    def ec(self, to, data, block="latest"):
        d = self.call("eth_call", [{"to": to, "data": data}, block])
        return d.get("result") if "result" in d else d
