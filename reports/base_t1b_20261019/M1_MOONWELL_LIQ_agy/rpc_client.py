import time
import json
import os
import requests
import threading
from typing import Dict, Any, List, Optional

ENDPOINTS = [
    "https://base.gateway.tenderly.co",
    "https://base-mainnet.public.blastapi.io",
    "https://mainnet.base.org",
    "https://base.api.pocket.network"
]

class RPCClient:
    def __init__(self, log_path: str = "rpc_log.jsonl", cache_path: Optional[str] = "rpc_cache.jsonl", max_budget: int = 40000):
        self.log_path = log_path
        self.cache_path = cache_path
        self.max_budget = max_budget
        self.total_requests = 0
        self.lock = threading.Lock()
        
        # Endpoint state: last_req_time, is_active, consecutive_failures
        self.endpoints = []
        for ep in ENDPOINTS:
            self.endpoints.append({
                "url": ep,
                "last_call_time": 0.0,
                "active": True,
                "backoff_until": 0.0,
                "failure_count": 0
            })
            
        self.current_ep_idx = 0
        self.cache: Dict[str, Any] = {}
        self.cache_dirty = False
        
        # Load cache if exists
        if self.cache_path and os.path.exists(self.cache_path):
            try:
                with open(self.cache_path, "r", encoding="utf-8") as f:
                    for line in f:
                        if line.strip():
                            item = json.loads(line)
                            k = item.get("k")
                            v = item.get("v")
                            if k is not None:
                                self.cache[k] = v
            except Exception as e:
                print(f"Warning loading cache: {e}")

    def _save_cache_entry(self, key: str, value: Any):
        if not self.cache_path:
            return
        try:
            with open(self.cache_path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"k": key, "v": value}) + "\n")
        except Exception as e:
            print(f"Warning appending cache: {e}")

    def log_call(self, endpoint: str, method: str, params_summary: str, status_code: int, elapsed_ms: float, response_len: int, error: Optional[str] = None):
        entry = {
            "timestamp": time.time(),
            "iso_time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "endpoint": endpoint,
            "method": method,
            "params_summary": params_summary[:128],
            "status_code": status_code,
            "elapsed_ms": round(elapsed_ms, 2),
            "response_len": response_len,
            "total_count": self.total_requests,
            "error": error
        }
        try:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
        except Exception as e:
            print(f"Warning logging rpc call: {e}")

    def _select_endpoint(self) -> Optional[Dict[str, Any]]:
        now = time.time()
        with self.lock:
            active_eps = [ep for ep in self.endpoints if ep["active"]]
            if not active_eps:
                return None
            
            # Find an endpoint whose backoff_until <= now
            candidates = [ep for ep in active_eps if ep["backoff_until"] <= now]
            if not candidates:
                # Need to sleep until earliest backoff
                earliest = min(ep["backoff_until"] for ep in active_eps)
                sleep_sec = max(0.1, earliest - now)
                time.sleep(min(sleep_sec, 5.0))
                return self._select_endpoint()
                
            self.current_ep_idx = (self.current_ep_idx + 1) % len(candidates)
            chosen = candidates[self.current_ep_idx]
            
            # Enforce max 2 req/sec per endpoint (0.5s interval)
            elapsed = now - chosen["last_call_time"]
            if elapsed < 0.5:
                time.sleep(0.5 - elapsed)
            chosen["last_call_time"] = time.time()
            return chosen

    def call(self, method: str, params: List[Any], use_cache: bool = True) -> Any:
        cache_key = f"{method}:{json.dumps(params, sort_keys=True)}"
        if use_cache and cache_key in self.cache:
            return self.cache[cache_key]

        with self.lock:
            if self.total_requests >= self.max_budget:
                raise RuntimeError(f"Exceeded RPC max budget: {self.max_budget}")
            self.total_requests += 1

        payload = {
            "jsonrpc": "2.0",
            "method": method,
            "params": params,
            "id": self.total_requests
        }
        headers = {
            "User-Agent": "mev-research-m1/1.0",
            "Content-Type": "application/json"
        }

        params_summary = str(params)
        max_retries = 8
        retry_count = 0

        while retry_count < max_retries:
            ep_info = self._select_endpoint()
            if not ep_info:
                raise RuntimeError("All RPC endpoints have been deactivated!")

            ep_url = ep_info["url"]
            t0 = time.time()
            try:
                resp = requests.post(ep_url, json=payload, headers=headers, timeout=12)
                elapsed_ms = (time.time() - t0) * 1000
                status = resp.status_code

                if status == 200:
                    data = resp.json()
                    if "result" in data:
                        res = data["result"]
                        # For getTransactionReceipt and getBlockByNumber, null means not found or lagging node
                        if res is None and method in ("eth_getTransactionReceipt", "eth_getBlockByNumber"):
                            ep_info["failure_count"] += 1
                            time.sleep(0.5)
                            retry_count += 1
                            continue

                        self.log_call(ep_url, method, params_summary, status, elapsed_ms, len(resp.content))
                        ep_info["failure_count"] = 0
                        if use_cache and res is not None:
                            self.cache[cache_key] = res
                            self._save_cache_entry(cache_key, res)
                        return res
                    elif "error" in data:
                        err_msg = str(data["error"])
                        self.log_call(ep_url, method, params_summary, status, elapsed_ms, len(resp.content), error=err_msg)
                        if "rate limit" in err_msg.lower() or "too many" in err_msg.lower():
                            ep_info["failure_count"] += 1
                            backoff = min(600, 30 * (2 ** (ep_info["failure_count"] - 1)))
                            ep_info["backoff_until"] = time.time() + backoff
                        else:
                            # Other RPC error
                            raise RuntimeError(f"RPC error: {err_msg}")
                elif status in (429, 500, 502, 503, 504):
                    self.log_call(ep_url, method, params_summary, status, elapsed_ms, len(resp.content), error=f"HTTP {status}")
                    ep_info["failure_count"] += 1
                    backoff = min(600, 30 * (2 ** (ep_info["failure_count"] - 1)))
                    ep_info["backoff_until"] = time.time() + backoff
                elif status in (401, 403):
                    # Cloudflare / Forbidden / quota exceeded -> permanently deactivate
                    self.log_call(ep_url, method, params_summary, status, elapsed_ms, len(resp.content), error=f"HTTP {status} - deactivating")
                    ep_info["active"] = False
                else:
                    self.log_call(ep_url, method, params_summary, status, elapsed_ms, len(resp.content), error=f"HTTP {status}")
            except Exception as e:
                elapsed_ms = (time.time() - t0) * 1000
                self.log_call(ep_url, method, params_summary, 0, elapsed_ms, 0, error=str(e))
                ep_info["failure_count"] += 1
                backoff = min(300, 15 * (2 ** (ep_info["failure_count"] - 1)))
                ep_info["backoff_until"] = time.time() + backoff

            retry_count += 1
            time.sleep(1.0)

        raise RuntimeError(f"Failed RPC request after {max_retries} attempts: {method} {params_summary}")

    def get_code(self, address: str, block: str = "latest") -> str:
        return self.call("eth_getCode", [address, block])

    def get_transaction_count(self, address: str, block: str = "latest") -> int:
        res = self.call("eth_getTransactionCount", [address, block])
        return int(res, 16)

    def get_transaction_receipt(self, tx_hash: str) -> Optional[Dict[str, Any]]:
        return self.call("eth_getTransactionReceipt", [tx_hash])

    def eth_call(self, to: str, data: str, block: str = "latest") -> str:
        return self.call("eth_call", [{"to": to, "data": data}, block])

    def get_logs(self, address: str, topics: List[Any], from_block: int, to_block: int) -> List[Dict[str, Any]]:
        params = {
            "address": address,
            "topics": topics,
            "fromBlock": hex(from_block),
            "toBlock": hex(to_block)
        }
        # getLogs is safe to cache if both from_block and to_block are historical
        return self.call("eth_getLogs", [params])
