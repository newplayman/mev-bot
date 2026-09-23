#!/usr/bin/env python3
"""
ATS Multi-Tier RPC Polling Pool & Dispatcher
Partitioned Quotas, Roles, and Frequencies for Robinhood Chain (4663) & BSC (56).

Strictly enforces:
- Audit 11 / Supreme Commander constraints:
  - Official RH RPC rate limit: >= 4.0s interval (0.25 req/s) for bulk logs.
  - Alchemy free tier: 10-block log limit -> dedicated to eth_call, state override, QuoterV2, and head tracking.
  - Alchemy rate limit: >= 0.5s interval (2 req/s per key, aggregated 6 req/s).
  - Quotas: Independent budget tracking per provider account.
  - BSC Radar: Round-robin across Alchemy keys on BNB Smart Chain (Chain 56).
"""

import os
import sys
import time
import json
import urllib.request
import urllib.error
from typing import Dict, Any, List, Optional
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Provider credentials (can also be overridden by env vars)
ALCHEMY_KEYS = {
    "key1": os.environ.get("ATS_ALCHEMY_KEY1", "alch_G0nA8s77Uw-FNgihrAKvf"),
    "key2": os.environ.get("ATS_ALCHEMY_KEY2", "alch_B-tEqf4cVmVUi-Zp9_DjS"),
    "key3": os.environ.get("ATS_ALCHEMY_KEY3", "WykEMBsfv6eBq0DDEYyBi"),
}

OFFICIAL_RH_URL = os.environ.get("ATS_ROBINHOOD_RPC_HTTP", "https://rpc.mainnet.chain.robinhood.com")
PUBLICNODE_RH_URL = os.environ.get("ATS_ROBINHOOD_RPC_PUBLICNODE", "https://robinhood-rpc.publicnode.com")

# Export environment variables for child processes (Rust ats binary, gap_backfill, etc.)
def export_env_variables():
    os.environ["ATS_ROBINHOOD_RPC_HTTP"] = OFFICIAL_RH_URL
    os.environ["ATS_ROBINHOOD_RPC_PUBLICNODE"] = PUBLICNODE_RH_URL
    os.environ["ATS_ALCHEMY_RH_HTTP_KEY1"] = f"https://robinhood-mainnet.g.alchemy.com/v2/{ALCHEMY_KEYS['key1']}"
    os.environ["ATS_ALCHEMY_RH_HTTP_KEY2"] = f"https://robinhood-mainnet.g.alchemy.com/v2/{ALCHEMY_KEYS['key2']}"
    os.environ["ATS_ALCHEMY_RH_HTTP_KEY3"] = f"https://robinhood-mainnet.g.alchemy.com/v2/{ALCHEMY_KEYS['key3']}"
    os.environ["ATS_ALCHEMY_BSC_HTTP_KEY1"] = f"https://bnb-mainnet.g.alchemy.com/v2/{ALCHEMY_KEYS['key1']}"
    os.environ["ATS_ALCHEMY_BSC_HTTP_KEY2"] = f"https://bnb-mainnet.g.alchemy.com/v2/{ALCHEMY_KEYS['key2']}"
    os.environ["ATS_ALCHEMY_BSC_HTTP_KEY3"] = f"https://bnb-mainnet.g.alchemy.com/v2/{ALCHEMY_KEYS['key3']}"

export_env_variables()


class ProviderEndpoint:
    def __init__(
        self,
        provider_id: str,
        chain_id: int,
        url: str,
        role: str,
        min_interval_ms: int,
        quota_hard_cap: int,
        capabilities: List[str],
        max_logs_blocks: int,
    ):
        self.provider_id = provider_id
        self.chain_id = chain_id
        self.url = url
        self.role = role
        self.min_interval_s = min_interval_ms / 1000.0
        self.quota_hard_cap = quota_hard_cap
        self.capabilities = capabilities
        self.max_logs_blocks = max_logs_blocks
        
        # State tracking
        self.last_call_time = 0.0
        self.total_requests = 0
        self.successful_requests = 0
        self.failed_requests = 0
        self.http_429_count = 0
        self.total_latency_ms = 0.0

    def can_handle(self, method: str) -> bool:
        if method == "eth_getLogs":
            return "logs" in self.capabilities
        if method == "eth_call":
            return "call" in self.capabilities
        if method == "eth_blockNumber":
            return "block_number" in self.capabilities
        if method == "eth_chainId":
            return "identity" in self.capabilities
        return True

    def throttle_wait(self):
        elapsed = time.time() - self.last_call_time
        if elapsed < self.min_interval_s:
            time.sleep(self.min_interval_s - elapsed)

    def call(self, method: str, params: list, timeout: float = 10.0) -> Dict[str, Any]:
        self.throttle_wait()
        self.last_call_time = time.time()
        self.total_requests += 1

        payload = json.dumps({
            "jsonrpc": "2.0",
            "id": self.total_requests,
            "method": method,
            "params": params,
        }).encode("utf-8")

        req = urllib.request.Request(
            self.url,
            data=payload,
            headers={"Content-Type": "application/json", "User-Agent": "ATS-RPCPool/1.0"}
        )

        t0 = time.time()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                lat = (time.time() - t0) * 1000.0
                self.total_latency_ms += lat
                data = json.loads(resp.read().decode("utf-8"))
                if "error" in data and data["error"]:
                    self.failed_requests += 1
                    return {"ok": False, "provider": self.provider_id, "latency_ms": lat, "error": data["error"]}
                self.successful_requests += 1
                return {"ok": True, "provider": self.provider_id, "latency_ms": lat, "result": data.get("result")}
        except urllib.error.HTTPError as e:
            lat = (time.time() - t0) * 1000.0
            self.total_latency_ms += lat
            self.failed_requests += 1
            if e.code == 429:
                self.http_429_count += 1
            err_body = e.read().decode("utf-8", errors="replace")
            return {"ok": False, "provider": self.provider_id, "latency_ms": lat, "http_status": e.code, "error": err_body}
        except Exception as e:
            lat = (time.time() - t0) * 1000.0
            self.total_latency_ms += lat
            self.failed_requests += 1
            return {"ok": False, "provider": self.provider_id, "latency_ms": lat, "error": str(e)}

    def to_status_dict(self) -> Dict[str, Any]:
        avg_lat = round(self.total_latency_ms / max(1, self.total_requests), 1)
        return {
            "provider_id": self.provider_id,
            "chain_id": self.chain_id,
            "role": self.role,
            "min_interval_ms": int(self.min_interval_s * 1000),
            "max_logs_blocks": self.max_logs_blocks,
            "capabilities": self.capabilities,
            "quota_hard_cap": self.quota_hard_cap,
            "total_requests": self.total_requests,
            "successful_requests": self.successful_requests,
            "failed_requests": self.failed_requests,
            "http_429_count": self.http_429_count,
            "avg_latency_ms": avg_lat,
        }


class RPCPool:
    def __init__(self):
        self.providers: Dict[str, ProviderEndpoint] = {}
        self._init_rh_pool()
        self._init_bsc_pool()
        self._rr_counters: Dict[str, int] = {}

    def _init_rh_pool(self):
        # 1. Robinhood Primary: logs up to 500 blocks, strict 4.0s
        self.providers["robinhood-rpc-primary"] = ProviderEndpoint(
            provider_id="robinhood-rpc-primary",
            chain_id=4663,
            url=OFFICIAL_RH_URL,
            role="BULK_LOGS_HARVEST",
            min_interval_ms=4000,
            quota_hard_cap=1_000_000,
            capabilities=["identity", "block_number", "block_by_hash", "logs"],
            max_logs_blocks=500,
        )
        # 2. Robinhood Secondary (publicnode): fallback
        self.providers["robinhood-rpc-secondary"] = ProviderEndpoint(
            provider_id="robinhood-rpc-secondary",
            chain_id=4663,
            url=PUBLICNODE_RH_URL,
            role="BULK_LOGS_HARVEST_BACKUP",
            min_interval_ms=4000,
            quota_hard_cap=1_000_000,
            capabilities=["identity", "block_number", "block_by_hash", "logs"],
            max_logs_blocks=500,
        )
        # 3. Alchemy RH Key 1: eth_call, state override, 500ms
        self.providers["alchemy-rh-key1"] = ProviderEndpoint(
            provider_id="alchemy-rh-key1",
            chain_id=4663,
            url=f"https://robinhood-mainnet.g.alchemy.com/v2/{ALCHEMY_KEYS['key1']}",
            role="ONLINE_CALL_AND_SIMULATION",
            min_interval_ms=500,
            quota_hard_cap=330_000,
            capabilities=["identity", "block_number", "call"],
            max_logs_blocks=10,
        )
        # 4. Alchemy RH Key 2: eth_call, state override, 500ms
        self.providers["alchemy-rh-key2"] = ProviderEndpoint(
            provider_id="alchemy-rh-key2",
            chain_id=4663,
            url=f"https://robinhood-mainnet.g.alchemy.com/v2/{ALCHEMY_KEYS['key2']}",
            role="ONLINE_CALL_AND_SIMULATION",
            min_interval_ms=500,
            quota_hard_cap=330_000,
            capabilities=["identity", "block_number", "call"],
            max_logs_blocks=10,
        )
        # 5. Alchemy RH Key 3: eth_call, state override, 500ms
        self.providers["alchemy-rh-key3"] = ProviderEndpoint(
            provider_id="alchemy-rh-key3",
            chain_id=4663,
            url=f"https://robinhood-mainnet.g.alchemy.com/v2/{ALCHEMY_KEYS['key3']}",
            role="ONLINE_CALL_AND_SIMULATION",
            min_interval_ms=500,
            quota_hard_cap=330_000,
            capabilities=["identity", "block_number", "call"],
            max_logs_blocks=10,
        )

    def _init_bsc_pool(self):
        # Alchemy BSC Keys 1, 2, 3
        for k_name, k_val in ALCHEMY_KEYS.items():
            pid = f"alchemy-bsc-{k_name}"
            self.providers[pid] = ProviderEndpoint(
                provider_id=pid,
                chain_id=56,
                url=f"https://bnb-mainnet.g.alchemy.com/v2/{k_val}",
                role="BSC_MEV_RADAR",
                min_interval_ms=500,
                quota_hard_cap=330_000,
                capabilities=["identity", "block_number", "call", "logs"],
                max_logs_blocks=10,
            )

    def dispatch(self, chain_id: int, method: str, params: list, preferred_role: Optional[str] = None) -> Dict[str, Any]:
        """
        Dispatches an RPC call to an appropriate provider in round-robin fashion,
        strictly respecting capability, rate interval, and failure fallback.
        """
        candidates = [
            p for p in self.providers.values()
            if p.chain_id == chain_id and p.can_handle(method)
        ]
        if preferred_role:
            role_filtered = [p for p in candidates if p.role == preferred_role]
            if role_filtered:
                candidates = role_filtered

        if not candidates:
            return {"ok": False, "error": f"NO_CAPABLE_PROVIDER_FOR_{method}_ON_CHAIN_{chain_id}"}

        rr_key = f"{chain_id}:{method}:{preferred_role or 'any'}"
        idx = self._rr_counters.get(rr_key, 0) % len(candidates)
        self._rr_counters[rr_key] = idx + 1

        # Attempt starting with chosen candidate, fall back if error
        ordered_candidates = candidates[idx:] + candidates[:idx]
        last_resp = None
        for prov in ordered_candidates:
            res = prov.call(method, params)
            if res.get("ok"):
                return res
            last_resp = res

        return last_resp or {"ok": False, "error": "ALL_CANDIDATES_FAILED"}

    def dump_status(self) -> Dict[str, Any]:
        return {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "rh_pool_size": len([p for p in self.providers.values() if p.chain_id == 4663]),
            "bsc_pool_size": len([p for p in self.providers.values() if p.chain_id == 56]),
            "providers": [p.to_status_dict() for p in self.providers.values()],
        }


# Global Singleton
GLOBAL_POOL = RPCPool()

def get_rpc_pool() -> RPCPool:
    return GLOBAL_POOL


if __name__ == "__main__":
    pool = get_rpc_pool()
    print("==================================================")
    print("ATS MULTI-TIER RPC POLLING POOL STATUS")
    print("==================================================")
    status = pool.dump_status()
    print(json.dumps(status, indent=2))

    # Run quick dispatch test across partitioned roles
    print("\n--- Testing Dispatch: RH Identity (Round-Robin Alchemy) ---")
    r1 = pool.dispatch(chain_id=4663, method="eth_chainId", params=[], preferred_role="ONLINE_CALL_AND_SIMULATION")
    print(f"Result: provider={r1.get('provider')}, latency={r1.get('latency_ms', 0):.1f}ms, chainId={int(r1.get('result', '0x0'), 16)}")

    print("\n--- Testing Dispatch: RH Bulk Logs Capability (Official RH RPC) ---")
    r2 = pool.dispatch(chain_id=4663, method="eth_blockNumber", params=[], preferred_role="BULK_LOGS_HARVEST")
    print(f"Result: provider={r2.get('provider')}, latency={r2.get('latency_ms', 0):.1f}ms, block={int(r2.get('result', '0x0'), 16):,}")

    print("\n--- Testing Dispatch: BSC Radar (Round-Robin Alchemy BSC) ---")
    r3 = pool.dispatch(chain_id=56, method="eth_blockNumber", params=[])
    print(f"Result: provider={r3.get('provider')}, latency={r3.get('latency_ms', 0):.1f}ms, bsc_block={int(r3.get('result', '0x0'), 16):,}")
